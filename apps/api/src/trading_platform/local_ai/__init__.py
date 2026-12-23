"""This computer's ability to run a local AI model: what it has, what fits, what to download.

Nothing here talks to a trading or broker system. It reads the machine, suggests a model from a
short fixed list (sizes verified against the Ollama registry), and asks a local Ollama server to
download one. The limits it reports are the app's own starting limits, not measured benchmarks.
"""
