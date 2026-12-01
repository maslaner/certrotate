import time


def wait_operators(kube, operators, timeout_s, settle_s=30, poll_s=15, degraded_grace=4, sleep=time.sleep, clock=time.monotonic):
    if not operators:
        return True, "no cluster operator to wait for"
    sleep(settle_s)
    start = clock()
    stable, degraded = 0, 0
    while clock() - start < timeout_s:
        bad, busy = [], []
        for name in operators:
            cond = kube.cluster_operator(name)
            if cond is None:
                return False, f"cluster operator {name} not found or not readable"
            if cond.get("Degraded"):
                bad.append(name)
            if cond.get("Progressing") or not cond.get("Available", False):
                busy.append(name)
        degraded = degraded + 1 if bad else 0
        if degraded >= degraded_grace:
            return False, f"cluster operator degraded: {', '.join(bad)}"
        stable = stable + 1 if not bad and not busy else 0
        if stable >= 2:
            return True, "cluster operators are stable"
        sleep(poll_s)
    return False, "timed out waiting for cluster operators: " + ", ".join(operators)
