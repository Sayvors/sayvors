import io
p = r"D:\code\sayvors\deck\seed_healthy_demo.py"
lines = io.open(p, encoding="utf-8").read().splitlines(keepends=True)
for i, l in enumerate(lines[35:46], 36):
    print(i, repr(l))
# Remove the dangling tuple lines 40-41 (1-indexed) which are the orphaned
# continuation of the duplicate Rami entry we tried to delete.
del lines[39:41]
io.open(p, "w", encoding="utf-8").write("".join(lines))
print("written")
