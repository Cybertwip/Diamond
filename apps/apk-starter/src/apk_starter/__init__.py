import os


def available_cpus() -> int:
    """Use the supervisor's CPU set, including on a restricted guest."""
    try:
        return max(1, len(os.sched_getaffinity(0)))
    except (AttributeError, OSError):
        return os.cpu_count() or 1
