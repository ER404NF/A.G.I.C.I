# Local AI and AI traders

[Guide contents](README.md)

## What works today

**AI traders cannot trade yet: that part is not built.** You can prepare one with a wallet, a model and a
playbook (your written instructions), and retire it. It places no orders. Nothing in this version uses the local model
yet, so downloading one only prepares your computer for later versions. If you want to save disk space, skip it.

The separate **research assistant** answers questions about what is on screen. It uses NVIDIA's online service, not your
local model, and needs [your own NVIDIA key](keys.md#research-assistant-nvidia). It sends your question and the data it
uses to NVIDIA. It has not been tried with a real key.

## What your computer needs

Open **Setup**. The card "Your computer" shows your memory, graphics card and free disk space, and marks one model as
recommended. The app offers these:

| Model | Download | Memory it needs, about |
|---|---|---|
| Qwen 3 1.7B | 1.4 GB | 1.6 GB |
| Llama 3.2 3B | 2.0 GB | 2.4 GB |
| Qwen 3 4B | 2.5 GB | 3 GB |
| Qwen 3 8B | 5.2 GB | 6.3 GB |
| Gemma 3 12B | 8.2 GB | 9.8 GB |
| Qwen 3 14B | 9.3 GB | 11.1 GB |
| Qwen 3 30B | 18.6 GB | 22.3 GB |
| Qwen 3 32B | 20.2 GB | 24.2 GB |

The memory number is the app's own rule of thumb: 1.2 times the download. If your **graphics card** has that much
memory, the model runs fast. If only your normal memory (RAM) does, it runs on the processor and is slow. The app reads
graphics memory only from NVIDIA cards, so with another card its advice may be too careful.

## Install Ollama and a model

Ollama is a separate free program that runs AI models on your computer. It needs Windows 10 22H2 or newer and at least
4 GB of disk space, plus the model
([Ollama's requirements](https://docs.ollama.com/windows)).

1. Open <https://ollama.com/download> and download the Windows version.
2. Run it. It does not need administrator rights.
3. In A.G.I.C.I., open **Setup** and check again. The message "Ollama is not running" should be gone.
4. Press **Download** next to the recommended model and wait. Keep the app open.

To remove a model later, open a terminal and type `ollama list`, then `ollama rm` and the model's name. To remove Ollama
itself, use Windows Settings, Apps.

## Create an AI trader

1. Make a [wallet](wallets.md) for it. Each trader needs its own.
2. Open **AI traders**, fill in the name, wallet and model, and write a playbook if you like.
3. Click **Create trader**.

**Retire** asks what the trader learned and lets you update its playbook. Its history stays. The wallet it used
is marked as stopped, which will matter only when wallets can trade.

![The AI traders page with one prepared trader, the form for a new one, and the notice that it does not trade in this version](../../site/assets/screenshots/traders.png)

*Sample data. The trader in the picture places no orders.*

## The Agent page

**Agent** shows how many chats, browsers and traders your computer may run at once. These are estimates, not
measurements. No browser is connected in this version.

Next: [Free keys](keys.md)
