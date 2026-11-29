# Legacy service tool reference

Source snapshot taken on 2026-11-28 from commit `91be77c`, before replacing
HPC-Pilot's Slurm, Warewulf, and Spack tools with native API client calls.

| Archived path | Original path |
| --- | --- |
| `slurm.py` | `hpc_pilot/tools/slurm.py` |
| `slurm_parsers.py` | `hpc_pilot/tools/slurm_parsers.py` |
| `spack.py` | `hpc_pilot/tools/spack.py` |
| `warewulf.py` | `hpc_pilot/tools/warewulf.py` compatibility module |
| `warewulf/` | `hpc_pilot/tools/warewulf/` package and its five service modules |

These ten Python files are unchanged copies for reviewing old tool names,
arguments, behavior, and orchestration. API replacements now live in
`hpc_pilot/tools/{slurm,warewulf,spack}.py`. The former active Warewulf
subpackage was removed to avoid shadowing the replacement module.

This directory is outside the distributed `hpc_pilot` package. Do not import it
from the runtime, add it to tool discovery, or use it as a CLI fallback. The
original decorators and imports are preserved, so importing archived modules
could register old tools or resolve helpers from the active implementation.

The prototype migration will expose supported API operations only. Unsupported
CLI operations can remain here for reference without being reimplemented.
Spack API profiles describe solver configuration rather than named production
environments; Warewulf overlay builds target nodes rather than overlay names.
