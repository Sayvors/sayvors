import subprocess
out = subprocess.run(["wmic", "process", "where", "name like '%python%' or name like '%uvicorn%'", "get", "ProcessId,CommandLine"],
                     capture_output=True, text=True)
print(out.stdout[:4000])
