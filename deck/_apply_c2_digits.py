import io, os

root = r"D:\code\sayvors\apps\web"
changed_files = 0
changed_total = 0
for dirpath, dirnames, filenames in os.walk(root):
    dirnames[:] = [d for d in dirnames if d not in ("node_modules", ".next", ".ruff_cache")]
    for fn in filenames:
        if not fn.endswith((".ts", ".tsx")) or ".test." in fn:
            continue
        p = os.path.join(dirpath, fn)
        try:
            s = io.open(p, encoding="utf-8").read()
        except Exception:
            continue
        n = s.count('"ar-SA"')
        if not n:
            continue
        s2 = s.replace('"ar-SA"', '"ar-SA-u-nu-latn"')
        io.open(p, "w", encoding="utf-8").write(s2)
        changed_files += 1
        changed_total += n
print(f"replaced {changed_total} occurrences in {changed_files} files")
