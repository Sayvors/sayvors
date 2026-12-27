import io
p = r"D:\code\sayvors\apps\web\app\dashboard\page.tsx"
s = io.open(p, encoding="utf-8").read()
reps = [
    ("t.dashboard.attention.tryN(d.generation_attempt)", "t.dashboard.attention.tryN(d.generation_attempt ?? 1)"),
    ("t.dashboard.attention.tryN(draft.generation_attempt)", "t.dashboard.attention.tryN(draft.generation_attempt ?? 1)"),
]
for a, b in reps:
    print(s.count(a), a)
    s = s.replace(a, b)
io.open(p, "w", encoding="utf-8").write(s)
print("done")
