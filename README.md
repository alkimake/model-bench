# Model Bench

Compare models on an existing Chat Completions server. Run one workload at a time, then open a single offline report to compare answers, patches, consistency and speed.

| Suite | Default run per model |
| --- | --- |
| `pi` | 8 repository fixes × 5 rounds, graded with public and hidden tests |
| `quality` | 100 single replies covering Python, repair, tool use, reasoning, formatting and retrieval |
| `throughput` | 5 rounds of code and prose generation (256 tokens each) and uncached prefill at 40,960 and 131,072 tokens |

## Quick start

Use Python 3.10+ on Linux. From the checkout, install the CLI and PyYAML in a virtual environment. Replace `my-model` with the exact ID your server returns.

```sh
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -e .
export MODELBENCH_BASE_URL=http://127.0.0.1:8080/v1
modelbench run quality -m my-model --task mod -o runs/smoke
```

Open `runs/smoke/results.html`. For authentication, set `MODELBENCH_API_KEY` in the host environment.

## Full runs

- **Quality** requires Bubblewrap (`bwrap`) with unprivileged user namespaces for Python grading. The server should accept tools, seeds and `reasoning_effort=none`. The grader uses the system Python in the sandbox. The prompts target Python 3.12.
- **Pi** also needs Bash, Git, socat, the Pi coding agent (tested with 1.8.0), Node with native TypeScript support, Go 1.24+ and GCC. Install the executables under `/usr/bin` or `/usr/local/bin` so the sandbox can see them. Pi requires streaming tool calls and token usage. An unscored read checks the connection first.
- **Throughput** needs server timing fields including `cache_n=0`. The default uses llama.cpp’s `/tokenize` and `/completion` for prefill. Use `--api chat` to calibrate through chat instead. Both modes verify actual token counts. Allow space for one output token beyond the longest prefill, or set `--prefill 4096,16384` or `--prefill 0` for decode only.

```sh
modelbench check
modelbench run all -m model-a -m model-b --engine llama.cpp
```

For a single suite replace `all` with `pi`, `quality` or `throughput`. Use `list pi` to see task IDs and `run --help` for all options. For example, try one round on a single task.

```sh
modelbench run pi -m my-model -r 1 --task paging -o runs/trial
```

Pi uses a fresh workspace, low reasoning effort, temperature 0.2 and the same five seeds across models. Each attempt gets 16 model calls, 8,192 output tokens and 420 seconds. `--context` sets Pi’s advertised window (default 32,768). Match it to your server. A strict pass requires a clean finish, changes confined to allowed files and both test sets passing.

## Edit the benchmarks

[modelbench/fixtures.yaml](modelbench/fixtures.yaml) contains the Pi repositories, tests and reference fixes, quality prompts, answer keys and tool schemas, and throughput prompts and prefill settings. The editable install above picks up changes on the next command.

For example, add this entry under `quality.cases`. Quote numeric answers for exact text checks. The runner appends the shared reasoning instruction.

```yaml
addition:
  group: reason
  prompt: What is two plus three?
  expected: "5"
```

Run `modelbench check quality` and then `modelbench run quality -m my-model --task addition -o runs/custom`. Use a fresh directory after changing a benchmark. Review edits to Pi files and commands before running them, since the sandbox executes them.

## Resume and export

Repeat the same command after an interruption. Each completed attempt is saved under `runs/raw/`. Only one runner can use a given output directory at a time. Keep the server idle during measurements. Use `--label` to compare different configurations of one model in the same directory, or `-o` for a separate experiment.

Each successful run exports `results.html`, `results.json` and CSV tables. Rebuild them offline from the same checkout, even partway through a run.

```sh
modelbench export -o runs -f html -f csv
```

Pi and the Python grader execute generated code. Use a disposable Linux environment with resource limits. Bubblewrap isolates the workspace and network, with a dedicated relay for Pi requests. Reports include model replies, patches and tool arguments. Review them before sharing.

## Testing the CLI

Run `python3 -m unittest discover -s tests` for local tests. Set `TEST_SANDBOX=1` to include the real Pi and Bubblewrap integration test. All tests use fixtures or a loopback server.
