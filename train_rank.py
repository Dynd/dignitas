import pickle, glob, numpy as np, collections, sys
groups = []
for f in sorted(glob.glob('rankdata/*.pkl')):
    for x in pickle.load(open(f, 'rb')):
        x['src'] = f.split('/')[-1].replace('.pkl', '').rstrip('abc') if 't2' in f or 'tr1' in f else f.split('/')[-1].replace('.pkl', '')
        if x['cands']: groups.append(x)
skip = set(sys.argv[1:])  # batches to leave out (reconstruction problems)
groups = [g for g in groups if g['src'] not in skip]
NAMES = ['S', 'gap', 'R_rel', 'dist_rel', '1-iou', 'logarea', 'dlen', 'dwid', 'logprob', 'height', 'multi']
def feats(g):
    c = g['cands'][:8]
    S0 = c[0]['S']; Rb = min(x['R'] for x in c); Db = min(x['dist'] for x in c)
    F = np.array([[x['S'], x['S'] - S0, x['R'] - Rb, x['dist'] - Db, 1 - x['iou'], abs(np.log(max(x['area'], 1e-3))),
                   abs(x['dlen']), abs(x['dwid']), np.log(max(x['prob'], 1e-3)), x['height'], float(x['nfiles'] > 1)] for x in c])
    y = np.array([x['case'] == g['truth'] for x in c], float)
    return F, y
data = [(g['src'],) + feats(g) for g in groups]
srcs = sorted({d[0] for d in data})
def train(rows, l2=1.0, it=3000, lr=0.05):
    Fall = np.vstack([F for _, F, y in rows]); mu, sd = Fall.mean(0), Fall.std(0) + 1e-6
    w = np.zeros(Fall.shape[1]); w[0] = -1.0  # start from "lowest outline difference wins"
    for _ in range(it):
        g = l2 * w / len(rows)
        for _, F, y in rows:
            if y.sum() == 0: continue
            Z = (F - mu) / sd; s = Z @ w; p = np.exp(s - s.max()); p /= p.sum()
            t = y / y.sum()
            g -= Z.T @ (t - p) / len(rows)
        w -= lr * g
    return w, mu, sd
def top1(rows, model=None):
    ok = 0
    for _, F, y in rows:
        if model is None: k = 0
        else:
            w, mu, sd = model; k = int(np.argmax(((F - mu) / sd) @ w))
        ok += y[k] > 0
    return ok
tot_b = tot_m = n = 0
print(f'{len(data)} crowns from {len(srcs)} batches; right case among the candidates: {sum(1 for _, F, y in data if y.sum() > 0)}')
for s in srcs:
    test = [d for d in data if d[0] == s]; tr = [d for d in data if d[0] != s]
    m = train(tr)
    b, l = top1(test), top1(test, m)
    tot_b += b; tot_m += l; n += len(test)
    print(f'  {s:42s} {len(test):3d} crowns | right first now {b:3d} | with the learned ranking {l:3d}')
print(f'ALL (each batch judged by a model trained on the others): now {tot_b}/{n} = {100 * tot_b / n:.1f}% | learned {tot_m}/{n} = {100 * tot_m / n:.1f}%')
w, mu, sd = train(data, l2=20.0)
print('weights:', {k: round(float(v), 2) for k, v in zip(NAMES, w)})
pickle.dump({'w': w, 'mu': mu, 'sd': sd, 'names': NAMES}, open('rank_model.pkl', 'wb'))
