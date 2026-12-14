# Copyright (c) 2026, Parallel Systems Architecture Laboratory (PARSA), EPFL.
# All rights reserved.
#
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the following conditions are
# met: redistributions of source code must retain the above copyright
# notice, this list of conditions and the following disclaimer;
# redistributions in binary form must reproduce the above copyright
# notice, this list of conditions and the following disclaimer in the
# documentation and/or other materials provided with the distribution;
# neither the name of the copyright holders nor the names of its
# contributors may be used to endorse or promote products derived from
# this software without specific prior written permission.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
# "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
# LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
# A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
# OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
# SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
# LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
# DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
# THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
# (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
# OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

from m5.params import *
from m5.SimObject import SimObject


class ArmVATranslator(SimObject):
    """
    Converts the L2 TLB state of one CPU from a WormCacheQFlex snapshot into
    gem5 TLB entries. For each entry of the snapshot, it walks the page tables
    of the restored guest with gem5's own table walker and keeps the entry
    that the walker produces. ArmTLBRestorer loads the result.

    It runs at startup and leaves the CPU's registers modified, so do not
    simulate anything after it.
    """

    type = "ArmVATranslator"
    cxx_class = "gem5::ArmISA::VATranslator"
    cxx_header = "arch/arm/va_translator.hh"

    cpu = Param.BaseCPU("CPU whose TLB state is converted")
    va_file = Param.String(
        "gem5 TLB file of the snapshot (gem5-tlbs-0.json or .json.zstd)"
    )
    out_dir = Param.String("Existing directory for the converted TLB (m5.cpt)")
