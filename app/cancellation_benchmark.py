"""Guided acoustic cancellation test; no microphone audio is saved."""
import argparse
import asyncio
import json
import math
from pathlib import Path
import statistics
import struct
import time
import uuid
from datetime import datetime,timezone
from app.audio.cancellation_measure import estimate_tail, tone_established
from app.audio.pipewire import CaptureDevice,PlaybackDevice
from app.contracts.events import EventRecorder
from app.contracts.trace import validate_trace

RATE=16000
SAMPLES=320
FREQ=400
TONE=struct.pack("<320h",*(int(1000*math.sin(2*math.pi*FREQ*i/RATE)) for i in range(SAMPLES)))
SIN=[math.sin(2*math.pi*FREQ*i/RATE) for i in range(SAMPLES)]
COS=[math.cos(2*math.pi*FREQ*i/RATE) for i in range(SAMPLES)]

def amplitude(data):
    vals=struct.unpack("<320h",data)
    a=sum(v*s for v,s in zip(vals,SIN))*2/SAMPLES
    b=sum(v*c for v,c in zip(vals,COS))*2/SAMPLES
    return math.hypot(a,b)

async def measure(source,sink,trace_path):
    frames=[]
    with trace_path.open("x",encoding="utf-8") as stream:
        rec=EventRecorder(stream,run_id="cancel-"+uuid.uuid4().hex)
        cap=CaptureDevice(source,recorder=rec)
        play=PlaybackDevice(sink,recorder=rec)
        async def capture():
            while True:
                frame=await asyncio.wait_for(cap.read(),3)
                frames.append((frame.monotonic_ns,amplitude(frame.data)))
        async def feed(generation):
            deadline=time.monotonic()
            while True:
                await play.write(generation,TONE)
                deadline+=.02
                await asyncio.sleep(max(0,deadline-time.monotonic()))
        capture_task=None; feeder=None; results=[]
        try:
            await cap.open()
            capture_task=asyncio.create_task(capture())
            print("Measuring background; stay quiet.",flush=True)
            await asyncio.sleep(1.5)
            for label,duration in (("early",2),("middle",4),("late",6)):
                background=[v for _,v in frames[-50:]]
                if len(background)<20: raise RuntimeError("insufficient background capture")
                baseline=sorted(background)[int(.95*(len(background)-1))]
                print(f"{label}: playing tone for {duration} seconds, then cancelling.",flush=True)
                gen=await play.start()
                feeder=asyncio.create_task(feed(gen))
                await asyncio.sleep(duration)
                wait_started=time.monotonic()
                established=False
                while time.monotonic()-wait_started < 4:
                    if feeder.done(): await feeder
                    if capture_task.done(): await capture_task
                    if tone_established(frames,time.monotonic_ns(),baseline):
                        established=True
                        break
                    await asyncio.sleep(.1)
                readiness_wait=round(time.monotonic()-wait_started,2)
                feeder.cancel()
                try: await feeder
                except asyncio.CancelledError: pass
                feeder=None
                cancel_ns=time.monotonic_ns()
                await play.cancel(gen)
                try:
                    await play.write(gen,TONE)
                    stale_rejected=False
                except ValueError: stale_rejected=True
                await asyncio.sleep(3)
                if capture_task.done(): await capture_task
                result=(estimate_tail(frames,cancel_ns,baseline) if established else
                        {"valid":False,"reason":"tone did not become reliably detectable before cancellation"})
                result["readiness_wait_seconds"]=readiness_wait
                bins=[]
                for second in range(3):
                    values=[v for t,v in frames if cancel_ns+second*1_000_000_000 <= t < cancel_ns+(second+1)*1_000_000_000]
                    bins.append({"median":round(statistics.median(values),2),"max":round(max(values),2)} if values else None)
                result["post_cancel_tone_amplitude_by_second"]=bins
                result.update({"point":label,"requested_playback_seconds":duration,"stale_write_rejected":stale_rejected})
                results.append(result)
                print(json.dumps(result),flush=True)
                await asyncio.sleep(.5)
        finally:
            if feeder:
                feeder.cancel()
                try: await feeder
                except asyncio.CancelledError: pass
            if capture_task:
                capture_task.cancel()
                try: await capture_task
                except asyncio.CancelledError: pass
            await play.close(); await cap.close()
    with trace_path.open(encoding="utf-8") as f: errors=validate_trace(f)
    return results,errors

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",required=True,help="Raw physical mic PipeWire node")
    p.add_argument("--sink",required=True,help="PipeWire output sink (AEC sink if in use)")
    p.add_argument("--outdir",type=Path,default=Path("benchmarks/results"))
    args=p.parse_args()
    args.outdir.mkdir(parents=True,exist_ok=True)
    prefix="cancellation-"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"-"+uuid.uuid4().hex[:8]
    trace=args.outdir/(prefix+".jsonl")
    results,errors=asyncio.run(measure(args.source,args.sink,trace))
    report={"schema_version":"0.1","created_utc":datetime.now(timezone.utc).isoformat(),"source":args.source,"sink":args.sink,"tone_hz":FREQ,"trace":trace.name,"trace_errors":errors,"results":results,"limitations":"Microphone delivery timestamps include capture buffering and acoustic propagation; tone threshold is not a calibrated acoustic stop time. Background must remain quiet."}
    path=args.outdir/(prefix+".json")
    path.write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
    print(f"Report: {path}\nTrace: {trace}\nNo microphone audio saved.")
    return 0 if not errors and all(r["valid"] and r["stale_write_rejected"] for r in results) else 1

if __name__=="__main__": raise SystemExit(main())
