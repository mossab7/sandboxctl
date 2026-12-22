import json
from pathlib import Path
from statistics import median
ROOT=Path(__file__).resolve().parent/'results'

def read(name):
    meta,*groups,done=map(json.loads,(ROOT/(name+'.jsonl')).read_text().splitlines())
    assert done=={'verified':True} and meta['seconds']==3
    return meta,groups

def table(batches):
    print('|Jobs|Backend|Cold ms|Warm ms|CPU startup ms|Peak MiB|Steady cores|Rate/job|')
    print('|---'*8+'|')
    for width in (1,2,4,8):
        for name,groups in batches.items():
            subset=[g for g in groups if g['width']==width and 'rows' in g]
            assert [g['phase'] for g in subset]==['cold','warm','sustained']
            cold,warm,long=[g['rows'] for g in subset]
            assert all(len(rows)==width for rows in (cold,warm,long))
            def safe(values):
                values=list(values)
                return float("nan") if any(v!=v for v in values) else median(values)
            def cores(r):
                a,b=(r['phases'][label] for label in ('steady','STEADY'))
                return float("nan") if None in (b[1],a[1]) else (b[1]-a[1])/(b[0]-a[0])
            vals=[median(r['ready_ms'] for r in rows) for rows in (cold,warm)]
            vals += [safe(f(r) for r in long) for f in (
                lambda r:1000*r['phases']['WORK_READY'][1],lambda r:r['peak_scope_mib'],cores,lambda r:r['steady_rate'])]
            print(f'|{width}|{name}|'+'|'.join((f'{v:.2f}' if v==v else "n/a") for v in vals)+'|')
    print()

for mode in ('headless','graphics'):
    print('## '+mode.title()+'\n')
    hashes=set()
    batches={}
    for backend in ['native','namespace','kvm']+(['runsc','runsc-kvm'] if mode=='headless' else []):
        meta,groups=read(backend+'-'+mode)
        hashes.add(meta['sha256'])
        if backend=='kvm' and mode=='graphics' and any(g.get('skipped') for g in groups):
            retry,more=read('kvm-graphics-8')
            hashes.add(retry['sha256'])
            groups+=more
        batches[backend]=groups
    assert len(hashes)==1
    print('Workload SHA-256 `'+hashes.pop()+'`\n')
    table(batches)
print('## Software graphics\n')
meta,groups=read('llvmpipe')
print('Workload SHA-256 `'+meta['sha256']+'`\n')
table({b:[g for g in groups if g['backend']==b] for b in ['native','runsc']})
