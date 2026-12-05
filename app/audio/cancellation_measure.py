"""Estimate audible tone tail from microphone delivery timestamps."""
from statistics import median

def estimate_tail(frames, cancel_ns, baseline):
    """frames: (delivery time ns, tone amplitude); baseline is measured noise.

    Returns an invalid result when the tone or trailing silence is not observable.
    Times represent frame delivery, not calibrated acoustic timestamps.
    """
    pre=[v for t,v in frames if cancel_ns-500_000_000 <= t < cancel_ns]
    post=[(t,v) for t,v in frames if t >= cancel_ns]
    if len(pre)<5 or not post:
        return {"valid":False,"reason":"insufficient captured frames"}
    level=median(pre)
    if level <= max(4*baseline,4.0):
        return {"valid":False,"reason":"test tone not distinguishable before cancellation","baseline":baseline,"pre_level":level}
    threshold=max(4*baseline,0.15*level,4.0)
    above=[t for t,v in post if v>=threshold]
    last=above[-1] if above else cancel_ns
    if post[-1][0]-last < 300_000_000:
        return {"valid":False,"reason":"no sustained trailing silence","baseline":baseline,"pre_level":level,"threshold":threshold}
    return {"valid":True,"tail_ms":round((last-cancel_ns)/1_000_000,1),
            "baseline":round(baseline,2),"pre_level":round(level,2),
            "threshold":round(threshold,2),
            "note":"Frame delivery estimate; includes capture and acoustic path latency."}

def tone_established(frames, now_ns, baseline):
    """Require a sustained tone above the background in the last 500 ms."""
    recent=[v for t,v in frames if now_ns-500_000_000 <= t <= now_ns]
    threshold=max(4*baseline,4.0)
    return (len(recent)>=20 and median(recent)>threshold
            and sum(v>threshold for v in recent)/len(recent)>=0.75)
