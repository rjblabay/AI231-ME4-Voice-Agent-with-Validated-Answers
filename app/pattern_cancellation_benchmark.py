"""Compare cancellation on a shared sink-monitor/microphone timeline."""
import argparse,asyncio,json,math,random,statistics,struct,time,uuid
from datetime import datetime,timezone
from pathlib import Path
from app.audio.pattern_tail import analyze_channel
from app.audio.pipewire import PlaybackDevice
from app.cancellation_benchmark import amplitude
from app.contracts.events import EventRecorder
from app.contracts.trace import validate_trace

TONE=struct.pack("<320h",*(int(2000*math.sin(2*math.pi*400*i/16000)) for i in range(320)))
SILENCE=bytes(640)

async def run(source,sink,trace):
    frames=[]; reader=None; feeder=None; capture=None
    name="pattern-recorder-"+uuid.uuid4().hex[:8]
    with trace.open("x",encoding="utf-8") as stream:
        events=EventRecorder(stream,run_id="pattern-"+uuid.uuid4().hex)
        playback=PlaybackDevice(sink,recorder=events)
        async def collect():
            while True:
                data=await asyncio.wait_for(capture.stdout.readexactly(1280),3)
                raw=struct.unpack("<640h",data)
                a=amplitude(struct.pack("<320h",*raw[0::2]))
                b=amplitude(struct.pack("<320h",*raw[1::2]))
                frames.append((time.monotonic_ns(),a,b))
        async def feed(gen,seed):
            rnd=random.Random(seed);deadline=time.monotonic()
            while True:
                block=TONE if rnd.getrandbits(1) else SILENCE
                for _ in range(5):
                    await playback.write(gen,block)
                    deadline+=.02
                    await asyncio.sleep(max(0,deadline-time.monotonic()))
        try:
            capture=await asyncio.create_subprocess_exec("stdbuf","-o0","pw-record","--target","0","--latency","20ms","--rate","16000","--channels","2","--format","s16","--raw","--properties",json.dumps({"node.name":name}),"-",stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
            await asyncio.sleep(1)
            if capture.returncode is not None: raise RuntimeError("capture process failed")
            for output,input_port in ((source+":capture_MONO",name+":input_FL"),(sink+":monitor_FL",name+":input_FR")):
                p=await asyncio.create_subprocess_exec("pw-link",output,input_port,stderr=asyncio.subprocess.PIPE)
                _,err=await p.communicate()
                if p.returncode: raise RuntimeError("link failed: "+err.decode(errors="replace"))
            reader=asyncio.create_task(collect());await asyncio.sleep(1.5)
            results=[]
            for index,(label,duration) in enumerate((("early",2),("middle",4),("late",6))):
                background=frames[-50:]
                if len(background)<25:raise RuntimeError("insufficient baseline frames")
                def p95(values):
                    a=sorted(values)
                    return a[int(.95*(len(a)-1))]
                baselines=[p95([f[col] for f in background]) for col in (1,2)]
                gen=await playback.start()
                feeder=asyncio.create_task(feed(gen,429+index))
                print(f"{label}: playing pattern for at least {duration} seconds; stay quiet.",flush=True)
                await asyncio.sleep(duration)
                wait_start=time.monotonic();ready=False
                while time.monotonic()-wait_start<4:
                    if reader.done():await reader
                    if feeder.done():await feeder
                    now=time.monotonic_ns()
                    pre=[f for f in frames if now-1_000_000_000<=f[0]<=now]
                    # Avoid cancelling during a natural silent gap in the pattern.
                    if (len(pre)>=20 and now-pre[-1][0]<100_000_000
                        and all(sorted(f[col] for f in pre)[int(.9*(len(pre)-1))]>max(4*baselines[col-1],4) for col in (1,2))
                        and all(f[col]>max(4*baselines[col-1],4) for f in pre[-3:] for col in (1,2))):
                        ready=True;break
                    await asyncio.sleep(.1)
                wait=round(time.monotonic()-wait_start,2)
                feeder.cancel()
                try:await feeder
                except asyncio.CancelledError:pass
                feeder=None;cancel_ns=time.monotonic_ns()
                await playback.cancel(gen)
                try:
                    await playback.write(gen,TONE);stale=False
                except ValueError:stale=True
                await asyncio.sleep(3)
                if reader.done():await reader
                measurements={}
                for col,key in ((1,"microphone"),(2,"sink_monitor")):
                    data=[(t,f[col]) for f in frames for t in (f[0],)]
                    measurements[key]=analyze_channel(data,cancel_ns,baselines[col-1]) if ready else {"valid":False,"reason":"pattern not detected in both channels before cancellation"}
                result={"point":label,"requested_seconds":duration,"readiness_wait_seconds":wait,"stale_write_rejected":stale,**measurements}
                results.append(result);print(json.dumps(result),flush=True)
                await asyncio.sleep(.5)
        finally:
            if feeder:
                feeder.cancel()
                try:await feeder
                except asyncio.CancelledError:pass
            if reader:
                reader.cancel()
                try:await reader
                except asyncio.CancelledError:pass
            await playback.close()
            if capture:
                if capture.returncode is None:capture.terminate()
                await capture.wait()
    with trace.open(encoding="utf-8") as f:errors=validate_trace(f)
    return results,errors

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",required=True,help="Mono physical PipeWire mic node")
    p.add_argument("--sink",required=True,help="AEC sink node")
    p.add_argument("--outdir",type=Path,default=Path("benchmarks/results"))
    args=p.parse_args();args.outdir.mkdir(parents=True,exist_ok=True)
    prefix="pattern-cancel-"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"-"+uuid.uuid4().hex[:8]
    trace=args.outdir/(prefix+".jsonl")
    results,errors=asyncio.run(run(args.source,args.sink,trace))
    report={"created_utc":datetime.now(timezone.utc).isoformat(),"source":args.source,"sink":args.sink,"results":results,"trace":trace.name,"trace_errors":errors,"limitations":"Threshold crossings of 400 Hz energy, not proof of the exact pattern or acoustic silence. Both channels share a recorder sample timeline but have different internal latencies; timestamps are frame delivery times."}
    report_path=args.outdir/(prefix+".json")
    report_path.write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
    print(f"Report: {report_path}\nTrace: {trace}\nNo microphone audio saved.")
    return 0 if not errors and all(r["stale_write_rejected"] and r["microphone"]["valid"] and r["sink_monitor"]["valid"] for r in results) else 1
if __name__=="__main__":raise SystemExit(main())
