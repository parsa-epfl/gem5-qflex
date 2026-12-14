/*
 * Copyright (c) 2026, Parallel Systems Architecture Laboratory (PARSA), EPFL.
 * All rights reserved.
 *
 * Redistribution and use in source and binary forms, with or without
 * modification, are permitted provided that the following conditions are
 * met: redistributions of source code must retain the above copyright
 * notice, this list of conditions and the following disclaimer;
 * redistributions in binary form must reproduce the above copyright
 * notice, this list of conditions and the following disclaimer in the
 * documentation and/or other materials provided with the distribution;
 * neither the name of the copyright holders nor the names of its
 * contributors may be used to endorse or promote products derived from
 * this software without specific prior written permission.
 *
 * THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
 * "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
 * LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
 * A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
 * OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
 * SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
 * LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
 * DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
 * THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
 * (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
 * OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
 */

#include "arch/arm/va_translator.hh"

#include <sys/wait.h>
#include <unistd.h>

#include <algorithm>
#include <filesystem>
#include <fstream>
#include <iterator>

#include "arch/arm/mmu.hh"
#include "arch/arm/regs/misc.hh"
#include "base/cprintf.hh"
#include "base/logging.hh"
#include "base/trace.hh"
#include "cpu/thread_context.hh"
#include "debug/VATranslator.hh"
#include "mem/request.hh"
#include "nlohmann/json.hpp"
#include "sim/faults.hh"
#include "sim/serialize.hh"

namespace gem5
{

namespace ArmISA
{

namespace
{

/** Decompress a file with the zstd program */
std::string
readZstdFile(const std::string &path)
{
    int pipefd[2];
    fatal_if(pipe(pipefd) != 0, "Cannot create a pipe for %s\n", path);

    const pid_t pid = fork();
    fatal_if(pid < 0, "Cannot fork for %s\n", path);

    if (pid == 0) {
        dup2(pipefd[1], STDOUT_FILENO);
        close(pipefd[0]);
        close(pipefd[1]);
        execlp("zstd", "zstd", "-d", "-c", "--", path.c_str(),
               static_cast<char *>(nullptr));
        _exit(127);
    }

    close(pipefd[1]);
    std::string data;
    char buf[65536];
    ssize_t len;
    while ((len = read(pipefd[0], buf, sizeof(buf))) > 0)
        data.append(buf, len);
    close(pipefd[0]);

    int status = 0;
    waitpid(pid, &status, 0);
    fatal_if(!WIFEXITED(status) || WEXITSTATUS(status) != 0,
             "zstd failed for %s (is it installed?)\n", path);

    return data;
}

std::string
readFile(const std::string &path)
{
    std::ifstream file(path);
    fatal_if(!file, "Cannot open %s\n", path);
    return std::string(std::istreambuf_iterator<char>(file), {});
}

} // anonymous namespace

VATranslator::VATranslator(const ArmVATranslatorParams &p)
    : SimObject(p), cpu(p.cpu), vaFile(p.va_file), outDir(p.out_dir)
{
}

std::vector<VATranslator::VaEntry>
VATranslator::parseJSON() const
{
    // [cpu]["stlb"]["entries"][set]["entries"][way]
    std::vector<VaEntry> entries;
    try {
        const auto root = nlohmann::json::parse(
            std::filesystem::path(vaFile).extension() == ".zstd"
                ? readZstdFile(vaFile)
                : readFile(vaFile));
        const auto &sets = root.at(cpu->cpuId()).at("stlb").at("entries");

        for (const auto &set : sets) {
            for (const auto &ent : set.at("entries")) {
                const auto &regs = ent.at("misc_regs");
                const auto &asid = ent.at("asid");

                VaEntry e;
                e.n = ent.at("n");
                e.va = ent.at("vpn").get<Addr>() << e.n;
                e.pa = ent.at("ppn").get<Addr>() << e.n;
                e.ts = ent.at("ts");
                // "Global" or {"NonGlobal": asid}
                e.global = asid.is_string();
                e.asid = e.global ? 0 : asid.at("NonGlobal").get<uint16_t>();
                e.cpsr = regs.at("cpsr");
                e.sctlr_el1 = regs.at("sctlr_el1");
                e.tcr_el1 = regs.at("tcr_el1");
                e.ttbr0_el1 = regs.at("ttbr0_el1");
                e.ttbr1_el1 = regs.at("ttbr1_el1");
                e.mair_el1 = regs.at("mair_el1");
                entries.push_back(e);
            }
        }
    } catch (const nlohmann::json::exception &ex) {
        fatal("%s: no L2 TLB of CPU %d in %s: %s\n",
              name(), cpu->cpuId(), vaFile, ex.what());
    }

    std::sort(entries.begin(), entries.end(),
              [](const VaEntry &a, const VaEntry &b) { return a.ts > b.ts; });

    return entries;
}

bool
VATranslator::translate(const VaEntry &e, ThreadContext *tc,
                        TlbEntry &out) const
{
    MMU *mmu = getMMUPtr(tc);

    // Walk in the address space the entry was recorded in, and not through
    // entries left by the previous walks.
    tc->setMiscReg(MISCREG_CPSR, e.cpsr);
    tc->setMiscReg(MISCREG_SCTLR_EL1, e.sctlr_el1);
    tc->setMiscReg(MISCREG_TCR_EL1, e.tcr_el1);
    tc->setMiscReg(MISCREG_TTBR0_EL1, e.ttbr0_el1);
    tc->setMiscReg(MISCREG_TTBR1_EL1, e.ttbr1_el1);
    tc->setMiscReg(MISCREG_MAIR_EL1, e.mair_el1);
    mmu->invalidateMiscReg();
    mmu->s1State.updateMiscReg(tc, MMU::NormalTran);
    mmu->flushAll();

    auto req = std::make_shared<Request>(
        e.va, 1, 0, Request::funcRequestorId, 0, tc->contextId());

    TlbEntry *te = nullptr;
    const Fault fault = mmu->getTE(
        &te, req, tc, BaseMMU::Read, nullptr, false /* timing */,
        true /* functional */, SecurityState::NonSecure, PASpace::NonSecure,
        MMU::NormalTran, false /* stage2 */);

    if (fault != NoFault) {
        DPRINTF(VATranslator, "VA %#x (asid %d): %s\n", e.va, e.asid,
                fault->name());
        return false;
    }

    out = *te;
    // The L2 TLB is shared, and the source does not tell whether the entry
    // was used for instructions or data.
    out.type = TypeTLB::unified;
    return true;
}

void
VATranslator::startup()
{
    ThreadContext *tc = cpu->getContext(0);
    const std::vector<VaEntry> entries = parseJSON();

    std::vector<TlbEntry> translated;
    int faults = 0;
    int stale = 0;
    for (const VaEntry &e : entries) {
        TlbEntry te;
        if (!translate(e, tc, te)) {
            faults++;
            continue;
        }
        // The guest changed the mapping after the entry was recorded. It also
        // invalidated the entry, which the snapshot can miss (a broadcast TLBI
        // from another CPU): a real TLB would not hold it any more.
        if (te.N != e.n || te.pAddr(e.va) != e.pa || te.global != e.global ||
            (!e.global && te.asid != e.asid)) {
            DPRINTF(VATranslator, "VA %#x: snapshot has PA %#x N %d asid %d "
                    "global %d, the walk gives %s\n",
                    e.va, e.pa, e.n, e.asid, e.global, te.print());
            stale++;
            continue;
        }
        translated.push_back(te);
    }

    std::ofstream cp(outDir + "/" + CheckpointIn::baseFilename);
    fatal_if(!cp, "%s: cannot write to %s\n", name(), outDir);
    {
        Serializable::ScopedCheckpointSection section(cp, "l2_shared");
        const int num_entries = translated.size();
        SERIALIZE_SCALAR(num_entries);
        for (int i = 0; i < num_entries; i++)
            translated[i].serializeSection(cp, csprintf("Entry%d", i));
    }

    inform("%s: %d L2 TLB entries in the snapshot, %d converted, %d dropped "
           "(%d no longer mapped, %d mapped differently)\n", name(),
           entries.size(), translated.size(), faults + stale, faults, stale);
}

} // namespace ArmISA
} // namespace gem5
