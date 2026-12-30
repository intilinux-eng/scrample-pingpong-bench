# Getting started on Windows with WSL 2

The project only builds and runs on Linux. WSL 2 is a Linux inside Windows, and that is enough to build the benchmark, change
it and try it out. The idea is to work entirely on the Linux side: the code lives in your Linux home folder, and VS Code
connects to it.

Tested with Ubuntu 26.04 and GCC 15.2.

## 1. Install WSL 2 and Ubuntu

Open PowerShell as administrator and run:

```powershell
wsl --install -d Ubuntu
```

Restart if Windows asks you to. Then open "Ubuntu" from the Start menu and create your Linux user.

## 2. Install the tools

In the Ubuntu terminal:

```bash
sudo apt update && sudo apt install -y build-essential git util-linux python3
sudo curl -fsSL -o /usr/local/bin/bazel \
  https://github.com/bazelbuild/bazelisk/releases/latest/download/bazelisk-linux-amd64
sudo chmod +x /usr/local/bin/bazel
```

If your PC has an ARM processor, take `bazelisk-linux-arm64` instead.

The `bazel` you just installed is actually Bazelisk. It reads `.bazelversion` and downloads the right Bazel the first time you
use it.

## 3. Clone the repository into your Linux home

```bash
cd ~
git clone https://github.com/intilinux-eng/scrample-pingpong-bench.git
cd scrample-pingpong-bench
```

Don't put it under `/mnt/c/...`, which is your Windows drive. It works, but the build is much slower there, and Bazel's
symlinks don't always behave. If you already have a copy on the Windows side, use the Linux one from now on, so you don't end
up editing two copies.

## 4. Open it in VS Code

Install the [WSL extension](https://marketplace.visualstudio.com/items?itemName=ms-vscode-remote.remote-wsl) in VS Code on
Windows. Then, in the Ubuntu terminal, inside the project folder:

```bash
code .
```

VS Code opens with "WSL: Ubuntu" in the bottom-left corner. From now on the terminal, the tasks and the debugger all run in
Linux. VS Code also suggests the other extensions the project uses (C/C++, Bazel, ShellCheck).

You can also do it from VS Code itself: run *WSL: Connect to WSL*, then *File > Open Folder* and pick
`~/scrample-pingpong-bench`.

## 5. Build

Press Ctrl+Shift+B, or type in the terminal:

```bash
bazel build --config=host -c opt //src/benchmark:score_pingpong_bench
```

The first build downloads and compiles a good part of S-CORE, so it takes several minutes. After that, builds are quick. Always
use `--config=host`: it sets flags that the S-CORE modules need, and without it the build fails.

## 6. Run it

*Terminal > Run Task...* and then *bench: quick run (no real-time setup)*, or in the terminal:

```bash
bazel run --config=host -c opt //src/benchmark:score_pingpong_bench -- \
  --service_instance_manifest=$PWD/src/benchmark/etc/mw_com_config.json \
  --benchmark_min_time=0.1s
```

It prints one line per test and payload size. If it gets to the end without an error, everything works.

To try two processes, open two terminals in the project folder:

```bash
# terminal 1: the Reflector waits for pings
bazel-bin/src/benchmark/score_pingpong_bench --role=reflector \
  --service_instance_manifest=$PWD/src/benchmark/etc/mw_com_config.json

# terminal 2: the Master runs the tests
bazel-bin/src/benchmark/score_pingpong_bench --role=master \
  --service_instance_manifest=$PWD/src/benchmark/etc/mw_com_config.json \
  --benchmark_min_time=0.1s
```

When the Master is done, stop the Reflector with Ctrl+C.

The program without mw::com needs no configuration:

```bash
bazel run --config=host -c opt //src/benchmark:ipc_baseline_bench -- --benchmark_min_time=0.1s
```

## What WSL 2 is good for (and what not)

WSL 2 is a virtual machine: Windows decides when its CPUs actually get to run. So the numbers you get there tell you that the
benchmark works, not how fast `mw::com` is. That's fine for writing code and checking changes. For numbers to compare, use the
workflow that makes the published ones ([06](06-comparing-releases.md#measure)).

## With Docker instead

If you'd rather use Docker, on Windows or on Linux: install the *Dev Containers* extension in VS Code and run *Dev Containers:
Reopen in Container*. It uses the same image as [eclipse-score/scrample](https://github.com/eclipse-score/scrample). Like
WSL 2, it's good for building and testing, not for measuring.
