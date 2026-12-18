"""HPC cluster management tools — re-exports for backward compatibility.

All hpc_* tool functions are importable directly from ``hpc_pilot.tools``.
Internal helpers (_run, _validate, check_*) are also re-exported so that
existing test patches targeting ``hpc_pilot.tools.<name>`` continue to work.
"""

from __future__ import annotations

# Make subprocess patchable at hpc_pilot.tools.subprocess
import subprocess  # noqa: F401

from hpc_pilot.skills.runner import (  # noqa: F401
    hpc_skill_describe,
    hpc_skill_run,
)
from hpc_pilot.tools._run import (  # noqa: F401
    _resolve_cluster,
    _run,
    check_ansible_available,
    check_slurm_available,
    check_spack_available,
    check_warewulf_available,
)
from hpc_pilot.tools._validation import (  # noqa: F401
    _NAME_RE,
    _USER_RE,
    _shquote,
    _validate,
)
from hpc_pilot.tools.ansible import (  # noqa: F401
    hpc_ansible_drift_check,
    hpc_ansible_inventory_from_truth,
    hpc_ansible_inventory_generate,
    hpc_ansible_playbook_check,
    hpc_ansible_playbook_list,
    hpc_ansible_playbook_run,
    hpc_ansible_role_list,
    hpc_ansible_run_history,
    hpc_ansible_vault_decrypt,
)
from hpc_pilot.tools.audit_tools import hpc_audit_query  # noqa: F401
from hpc_pilot.tools.evolve import (  # noqa: F401
    hpc_self_evolve,
    hpc_self_evolve_create_pr,
    hpc_self_evolve_promote,
)
from hpc_pilot.tools.health import hpc_cluster_health_check  # noqa: F401
from hpc_pilot.tools.jobs import (  # noqa: F401
    hpc_job_logs,
    hpc_job_status,
    hpc_job_submit_test,
    hpc_slurm_job_step_metrics,
)
from hpc_pilot.tools.metrics.prometheus import (  # noqa: F401
    _cluster_prometheus_url,
    hpc_fabric_ib_link_status,
    hpc_metrics_node_summary,
    hpc_metrics_prometheus_alerts,
    hpc_metrics_prometheus_query,
    hpc_storage_lustre_status,
    hpc_storage_mounts,
)
from hpc_pilot.tools.multi import hpc_multi_query  # noqa: F401
from hpc_pilot.tools.observability.gpu import (  # noqa: F401
    hpc_gpu_dcgm_diag,
    hpc_gpu_nvidia_smi,
)
from hpc_pilot.tools.observability.logs import (  # noqa: F401
    _redact_log_line,
    _redact_output,
    hpc_logs_dmesg_xid,
    hpc_logs_search,
    hpc_logs_slurmctld_tail,
    hpc_logs_slurmd_tail,
)
from hpc_pilot.tools.rag import hpc_rag_search, hpc_rag_subjects  # noqa: F401
from hpc_pilot.tools.services import hpc_slurm_service  # noqa: F401
from hpc_pilot.tools.slurm import (  # noqa: F401
    hpc_slurm_account_list,
    hpc_slurm_accounting,
    hpc_slurm_association_list,
    hpc_slurm_capabilities,
    hpc_slurm_config_show,
    hpc_slurm_fairshare,
    hpc_slurm_job_cancel,
    hpc_slurm_job_status,
    hpc_slurm_job_submit,
    hpc_slurm_job_update,
    hpc_slurm_node_drain,
    hpc_slurm_node_inspect,
    hpc_slurm_node_status,
    hpc_slurm_node_update,
    hpc_slurm_partition_list,
    hpc_slurm_ping,
    hpc_slurm_qos_list,
    hpc_slurm_queue,
    hpc_slurm_reservation_list,
    hpc_slurm_schema,
    hpc_slurm_sdiag,
)
from hpc_pilot.tools.slurm_parsers import (  # noqa: F401
    parse_reservations,
    parse_sacct,
    parse_sdiag,
    parse_squeue_long,
    parse_sshare,
)
from hpc_pilot.tools.spack import (  # noqa: F401
    hpc_spack_capabilities,
    hpc_spack_compilers,
    hpc_spack_concretize,
    hpc_spack_installations,
    hpc_spack_modules,
    hpc_spack_operation,
    hpc_spack_operation_cancel,
    hpc_spack_package_info,
    hpc_spack_packages,
    hpc_spack_profiles,
    hpc_spack_providers,
    hpc_spack_result,
)
from hpc_pilot.tools.storage import (  # noqa: F401
    hpc_storage_large_files,
    hpc_storage_lustre_balance,
    hpc_storage_quota_check,
    hpc_storage_scrub_orphans,
)
from hpc_pilot.tools.system import (  # noqa: F401
    hpc_config_backup,
    hpc_login_node_processes,
    hpc_multi_migration_plan,
    hpc_notify,
    hpc_usage_vs_budget,
)
from hpc_pilot.tools.users import (  # noqa: F401
    hpc_system_ssh_key_deploy,
    hpc_system_user_add,
    hpc_system_user_delete,
    hpc_system_user_group_add,
)
from hpc_pilot.tools.warewulf import (  # noqa: F401
    hpc_warewulf_capabilities,
    hpc_warewulf_image_build,
    hpc_warewulf_image_import,
    hpc_warewulf_image_list,
    hpc_warewulf_node_create,
    hpc_warewulf_node_fields,
    hpc_warewulf_node_overlays,
    hpc_warewulf_node_raw,
    hpc_warewulf_node_status,
    hpc_warewulf_node_update,
    hpc_warewulf_overlay_build,
    hpc_warewulf_overlay_file,
    hpc_warewulf_overlay_list,
    hpc_warewulf_overlay_write,
    hpc_warewulf_profile_create,
    hpc_warewulf_profile_list,
    hpc_warewulf_profile_update,
    hpc_warewulf_schema,
)
