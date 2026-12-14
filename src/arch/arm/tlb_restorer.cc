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

#include "arch/arm/tlb_restorer.hh"

#include <vector>

#include "arch/arm/pagetable.hh"
#include "base/cprintf.hh"
#include "base/logging.hh"
#include "sim/cur_tick.hh"
#include "sim/serialize.hh"

namespace gem5
{

namespace ArmISA
{

TLBRestorer::TLBRestorer(const ArmTLBRestorerParams &p)
    : SimObject(p), tlb(p.tlb), checkpointDir(p.checkpoint_dir)
{
}

void
TLBRestorer::startup()
{
    // At tick 0, the LRU policy cannot tell a filled way from an empty one,
    // and every insertion would replace the same way of the set.
    fatal_if(curTick() == 0, "%s: needs a restored checkpoint\n", name());

    CheckpointIn cp(checkpointDir);
    Serializable::ScopedCheckpointSection section(cp, "l2_shared");

    int num_entries;
    UNSERIALIZE_SCALAR(num_entries);
    fatal_if(num_entries > tlb->getsize(),
             "%s: %d entries in %s, but the TLB has %d\n",
             name(), num_entries, checkpointDir, tlb->getsize());

    std::vector<TlbEntry> entries(num_entries);
    for (int i = 0; i < num_entries; i++)
        entries[i].unserializeSection(cp, csprintf("Entry%d", i));

    // Entry0 is the most recently used. All entries get the same LRU
    // timestamp (the current tick), and between equal timestamps the LRU
    // policy evicts the lowest way, i.e. the first entry inserted in the set.
    // So insert the least recently used entry first.
    for (auto it = entries.rbegin(); it != entries.rend(); ++it)
        tlb->insert(TlbEntry::KeyType(*it), *it);

    inform("%s: restored %d entries into %s\n", name(), num_entries,
           tlb->name());
}

} // namespace ArmISA
} // namespace gem5
