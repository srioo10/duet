# Installing REM

You need Linux and about 4 GB of disk. Copy these from top to bottom:

```
# 1. the programs it uses, on Fedora:
sudo dnf install git curl cmake gcc-c++ bubblewrap ripgrep playerctl wireplumber brightnessctl python3-pytest
#    or on Debian and Ubuntu:
sudo apt install git curl cmake g++ bubblewrap ripgrep playerctl wireplumber brightnessctl python3-pytest

# 2. llama.cpp, built for your CPU:
git clone --depth 1 https://github.com/ggml-org/llama.cpp ~/.local/opt/llama.cpp
cmake -S ~/.local/opt/llama.cpp -B ~/.local/opt/llama.cpp/build -DGGML_NATIVE=ON -DCMAKE_BUILD_TYPE=Release
cmake --build ~/.local/opt/llama.cpp/build -j 6 --target llama-server
mkdir -p ~/.local/bin
ln -s ~/.local/opt/llama.cpp/build/bin/llama-server ~/.local/bin/

# 3. the model, and the small part that guesses ahead (3.2 GB together):
curl -L --create-dirs -o ~/.cache/rem-models/Qwen3.5-4B-Q4_K_M.gguf https://huggingface.co/unsloth/Qwen3.5-4B-GGUF/resolve/main/Qwen3.5-4B-Q4_K_M.gguf
curl -L --create-dirs -o ~/.cache/rem-models/mtp-Qwen3.5-4B-Q4_0.gguf https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF/resolve/main/mtp-Qwen3.5-4B-Q4_0.gguf

# 4. REM:
git clone https://github.com/srioo10/rem.git ~/rem
cd ~/rem
agent/rem setup-phone     # only if you want it on your phone: makes your ntfy topic
agent/rem                 # starts the model server and REM
```

`~/.local/bin` has to be on your PATH. If REM says it needs llama-server, log out and in once. Two more
programs are optional: `claude` (Claude Code), to start and watch agents, and `kaggle`, to watch Kaggle runs.

The tests, from the same folder. Two of the guard's need Claude Code installed, because they check that it is protected:

```
python3 -m pytest --ignore tests/test_duet.py      # the assistant and the guard, no model needed
python3 tests/try_brain.py exam                    # the 60 questions, with the model
python3 tests/learn.py tests/learn.json            # the learning test, with the model, about an hour
```
