"""Experimental PiDTLN 128-unit AEC inference using a paired 16 kHz reference.

Processing follows the MIT-licensed PiDTLN aec.py at commit
0ff5c0028143fdbb68c0d2fbd89818ca0aa22c7f. Offline use only.
"""
from pathlib import Path
import time
import numpy as np
from ai_edge_litert.interpreter import Interpreter

ROOT = Path(__file__).resolve().parent.parent

class DTLNAEC:
    def __init__(self):
        paths = [ROOT / "third_party/PiDTLN/models" / f"dtln_aec_128_quant_{i}.tflite" for i in (1, 2)]
        self.first, self.second = [Interpreter(model_path=str(p), num_threads=1) for p in paths]
        for model in (self.first, self.second): model.allocate_tensors()
        self.i1 = {d["name"]: d for d in self.first.get_input_details()}
        self.i2 = {d["name"]: d for d in self.second.get_input_details()}
        self.o1 = self.first.get_output_details(); self.o2 = self.second.get_output_details()
        self.state1 = np.zeros(self.i1["input_5"]["shape"], np.float32)
        self.state2 = np.zeros(self.i2["input_8"]["shape"], np.float32)
        self.mic = np.zeros(512, np.float32); self.ref = np.zeros(512, np.float32); self.out = np.zeros(512, np.float32)

    def process(self, mic, reference):
        if len(mic) != len(reference) or len(mic) % 128:
            raise ValueError("Inputs must have equal lengths divisible by 128")
        result = np.empty(len(mic), np.float32); durations = []
        for pos in range(0, len(mic), 128):
            t = time.perf_counter()
            self.mic[:-128] = self.mic[128:]; self.mic[-128:] = mic[pos:pos+128]
            self.ref[:-128] = self.ref[128:]; self.ref[-128:] = reference[pos:pos+128]
            spec = np.fft.rfft(self.mic).astype(np.complex64)
            ref_spec = np.fft.rfft(self.ref).astype(np.complex64)
            for key, value in (("input_3", np.abs(spec).reshape(1,1,-1)), ("input_4", np.abs(ref_spec).reshape(1,1,-1)), ("input_5", self.state1)):
                self.first.set_tensor(self.i1[key]["index"], value.astype(np.float32))
            self.first.invoke()
            mask = self.first.get_tensor(self.o1[0]["index"]); self.state1 = self.first.get_tensor(self.o1[1]["index"])
            estimate = np.fft.irfft(spec * mask.reshape(-1)).astype(np.float32).reshape(1,1,512)
            for key, value in (("input_6", estimate), ("input_7", self.ref.reshape(1,1,512)), ("input_8", self.state2)):
                self.second.set_tensor(self.i2[key]["index"], value)
            self.second.invoke()
            block = self.second.get_tensor(self.o2[0]["index"]).reshape(512); self.state2 = self.second.get_tensor(self.o2[1]["index"])
            self.out[:-128] = self.out[128:]; self.out[-128:] = 0; self.out += block
            result[pos:pos+128] = self.out[:128]
            durations.append((time.perf_counter() - t) * 1000)
        return result, durations
