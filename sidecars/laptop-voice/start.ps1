# Start the Assistant laptop voice sidecar. Needs vLLM and Hermes (API server on 127.0.0.1:8642) running in Ubuntu.
Set-Location $PSScriptRoot
& "$PSScriptRoot\.venv\Scripts\python.exe" -I "$PSScriptRoot\voice_assistant.py"
