# ANALIZAR v5: revisa flujos capturados (captura.py) con el modelo calibrado del cliente + las reglas,
# y entrega INCIDENTES: un aviso por ataque, ordenados por gravedad.
# Uso: python analizar.py datos/flujos.csv [--cliente mi_pyme]
#      python analizar.py datos/ensayo.csv --marcar-ataques   (tras un ensayo AUTORIZADO: guarda los flujos de ataque en datos/cliente_ataques.csv)
import argparse,json,sqlite3,time,csv
from pathlib import Path
import numpy as np
from vigia import read_flows,rules,incidents,load_list,EXPLICA
ROOT=Path(__file__).resolve().parent
def champion(client):
 db=ROOT/'evolution.sqlite'
 if not db.exists(): return None
 c=sqlite3.connect(db);r=c.execute('SELECT model,features,t,origin FROM champion WHERE client=? ORDER BY id DESC LIMIT 1',(client,)).fetchone()
 return dict(model=r[0],features=json.loads(r[1]),t=r[2],origin=r[3]) if r else None
def main():
 ap=argparse.ArgumentParser();ap.add_argument('flujos');ap.add_argument('--cliente',default='cliente_real');ap.add_argument('--marcar-ataques',action='store_true')
 a=ap.parse_args();fl=read_flows(a.flujos);bad=load_list(ROOT/'datos'/'ips_maliciosas.txt')
 al=rules(fl,bad)
 if a.marcar_ataques:
  out=ROOT/'datos'/'cliente_ataques.csv';hdr=list(fl[0].keys())
  with open(out,'w',newline='') as f:
   w=csv.DictWriter(f,hdr);w.writeheader();n=0
   for i,r in enumerate(fl):
    if al.get(i,set())&{'escaneo','fuerza_bruta'}: w.writerow(r);n+=1
  print('Flujos de ataque del ensayo guardados: %d en %s'%(n,out));return
 ch=champion(a.cliente);scores=t=None
 if ch:
  import lightgbm as lgb
  X=np.array([[float(r.get(k) or 0) for k in ch['features']] for r in fl]);scores=lgb.Booster(model_str=ch['model']).predict(X);t=ch['t']
  print('Modelo: campeón de "%s" (%s)'%(a.cliente,ch['origin']))
 else: print('Modelo: no hay campeón para "%s" todavía; solo reglas. Calibra primero con iniciar.py %s'%(a.cliente,a.cliente))
 inc=incidents(fl,al,scores,t)
 print('\nRevisados %d flujos. Incidentes: %d'%(len(fl),len(inc)))
 for k,r in enumerate(inc,1):
  print('\n[%d] %s  origen %s -> %s%s'%(k,r['severidad'],r['origen'],r['destino_principal'],' (+%d destinos)'%(r['destinos']-1) if r['destinos']>1 else ''))
  print('    %s, %d conexiones, %d puertos, %.0f s, empezó %s'%(', '.join('%s (%d)'%x for x in r['tipos'].items()),r['flujos'],r['puertos'],r['duracion_s'],time.strftime('%Y-%m-%d %H:%M:%S',time.localtime(r['inicio']))))
  for tp in r['tipos']: print('    - '+EXPLICA[tp])
 (ROOT/'incidentes.json').write_text(json.dumps(inc,indent=2,ensure_ascii=False))
 print('\nDetalle en incidentes.json')
if __name__=='__main__': main()
