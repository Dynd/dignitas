import pickle, glob, numpy as np, sys, itertools
groups = []
for f in sorted(glob.glob('rankdata2/*.pkl')):
    src = f.split('/')[-1].replace('.pkl', '')
    src = src.rstrip('abc') if src.startswith(('t2', 'tr1')) else src
    for x in pickle.load(open(f, 'rb')):
        x['src'] = src
        if x['cands']: groups.append(x)
BASE = ['S', 'gap', 'R_rel', 'dist_rel', '1-iou', 'logarea', 'dlen', 'dwid', 'logprob', 'height', 'multi']
NEW = ['side_agree', 'dscale', 'fine', 'fine_rel']
def sgn(r): return 1.0 if r < -0.05 else (-1.0 if r > 0.05 else 0.0)
def feats(g, names):
    c = g['cands'][:8]
    S0 = c[0]['S']; Rb = min(x['R'] for x in c); Db = min(x['dist'] for x in c); Fb = min(x['fine'] for x in c)
    rows = []
    for x in c:
        v = {'S': x['S'], 'gap': x['S'] - S0, 'R_rel': x['R'] - Rb, 'dist_rel': x['dist'] - Db, '1-iou': 1 - x['iou'],
             'logarea': abs(np.log(max(x['area'], 1e-3))), 'dlen': abs(x['dlen']), 'dwid': abs(x['dwid']),
             'logprob': np.log(max(x['prob'], 1e-3)), 'height': x['height'], 'multi': float(x['nfiles'] > 1),
             'side_agree': g['side'] * sgn(x['relief']), 'dscale': abs(x['scale'] - 1), 'fine': x['fine'], 'fine_rel': x['fine'] - Fb}
        rows.append([v[n] for n in names])
    return np.array(rows), np.array([x['case'] == g['truth'] for x in c], float)
def train(rows, l2=20.0, it=1500, lr=0.05):
    Fall = np.vstack([F for _, F, y in rows]); mu, sd = Fall.mean(0), Fall.std(0) + 1e-6
    w = np.zeros(Fall.shape[1]); w[0] = -1.0
    for _ in range(it):
        g = l2 * w / len(rows)
        for _, F, y in rows:
            if y.sum() == 0: continue
            Z = (F - mu) / sd; s = Z @ w; p = np.exp(s - s.max()); p /= p.sum()
            g -= Z.T @ (y / y.sum() - p) / len(rows)
        w -= lr * g
    return w, mu, sd
def top1(rows, m=None):
    return sum(y[0 if m is None else int(np.argmax(((F - m[1]) / m[2]) @ m[0]))] > 0 for _, F, y in rows)
def cv(names):
    data = [(g['src'],) + feats(g, names) for g in groups]
    srcs = sorted({d[0] for d in data}); tb = tm = n = worse = 0
    for s in srcs:
        test = [d for d in data if d[0] == s]; tr = [d for d in data if d[0] != s]
        m = train(tr); b, l = top1(test), top1(test, m); tb += b; tm += l; n += len(test); worse += l < b
    return tb, tm, n, worse
if __name__ == '__main__':
    sides = [g['side'] for g in groups]
    print(f'{len(groups)} crowns | crown side hint: from {min(sides):.2f} to {max(sides):.2f}')
    for extra in ([], ['side_agree'], ['dscale'], ['fine', 'fine_rel'], NEW):
        tb, tm, n, worse = cv(BASE + extra)
        print(f'  {"+ " + ", ".join(extra) if extra else "current measurements":40s} now {tb}/{n} | learned {tm}/{n} ({100 * (tm - tb) / n:+.1f} points) | batches made worse: {worse}', flush=True)
