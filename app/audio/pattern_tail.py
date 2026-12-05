"""Analyze threshold crossings on a shared capture timeline."""
def analyze_channel(frames, cancel_ns, baseline):
    pre=[v for t,v in frames if cancel_ns-1_000_000_000<=t<cancel_ns]
    post=[(t,v) for t,v in frames if t>=cancel_ns]
    if len(pre)<20 or len(post)<25:
        return {"valid":False,"reason":"insufficient frames"}
    ordered=sorted(pre); active=ordered[int(.9*(len(ordered)-1))]
    floor=max(4*baseline,4.0)
    if active<=floor:
        return {"valid":False,"reason":"pattern indistinguishable from background","baseline":round(baseline,2),"pre_p90":round(active,2)}
    threshold=max(floor,0.2*active)
    hits=[t for t,v in post if v>=threshold]
    last=hits[-1] if hits else None
    if post[-1][0]-(last if last is not None else cancel_ns)<500_000_000:
        return {"valid":False,"reason":"no observed trailing silence","threshold":round(threshold,2)}
    return {"valid":True,"last_active_after_cancel_ms":round((last-cancel_ns)/1e6,1) if last is not None else None,
            "threshold":round(threshold,2),"baseline":round(baseline,2),"pre_p90":round(active,2)}
