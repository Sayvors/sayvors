import io, os

root = r"D:\code\sayvors\apps\web"
hits = []
for dirpath, dirnames, filenames in os.walk(root):
    dirnames[:] = [d for d in dirnames if d not in ("node_modules", ".next", ".ruff_cache")]
    for fn in filenames:
        if not fn.endswith((".ts", ".tsx")):
            continue
        if ".test." in fn:
            continue
        p = os.path.join(dirpath, fn)
        try:
            s = io.open(p, encoding="utf-8").read()
        except Exception:
            continue
        n = s.count('"ar-SA"')
        if n:
            hits.append((p, n))
for p, n in sorted(hits):
    print(n, p)
print("files:", len(hits), "total:", sum(n for _, n in hits))
