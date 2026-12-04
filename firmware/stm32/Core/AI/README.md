# Generated model code

Everything else in this folder is generated or copied, so never edit it by hand. It's committed so
the project builds without any ST AI tooling installed.

The network is the secret-gesture one, `ml/model/secret_gesture_model.onnx`, which `ml/evaluate.py`
saves together with `secret_gesture_model.h` (the lock's limits and common shapes). After it does,
regenerate this folder with **ST Edge AI Core**. It ships inside the X-CUBE-AI 10.2.1 pack as
`Utilities\windows\stedgeai.exe` (ST Edge AI Core 2.2.0, the version the committed runtime is from),
but refuses to run from a path over 40 characters unless Windows long paths are on. A junction at a
short path gets around that:

```powershell
New-Item -ItemType Junction -Path D:\stai -Target "$env:USERPROFILE\STM32Cube\Repository\Packs\STMicroelectronics\X-CUBE-AI\10.2.1"
```

Then, from the repo root:

```bash
D:/stai/Utilities/windows/stedgeai.exe generate --model ml/model/secret_gesture_model.onnx --target stm32f4 --compression none --output <out> --workspace <scratch>
```

Copy `network*.c` and `network*.h` from `<out>`, and `ml/model/secret_gesture_model.h`, into this
folder. Then rewrite `firmware/stm32/test/secret_fixture.h` and run `test_secret.c` (see its header),
since a new network describes the fixture's recordings differently:

```bash
python firmware/stm32/test/make_secret_fixture.py
```

The input stays the ONNX's `(1, 2, 128)`: 128 right values, then 128 up. The generated code transposes
it itself.

`ml/reweight.py` only swaps weights inside the four-stroke classifier's graph, which this folder no
longer holds, so it is not for this network.

`Inc/` and `Lib/` are the runtime from that same install (the library is
`Lib/GCC/ARMCortexM4/NetworkRuntime1020_CM4_GCC.a`). They only change with a new generator version,
and then the library's name in `.cproject` changes too.
