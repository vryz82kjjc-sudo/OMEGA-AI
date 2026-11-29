# VIGIA v5: reglas para lo que el modelo no ve (escaneos, fuerza bruta, balizas de malware, IPs maliciosas)
# y agrupacion de TODAS las alertas en incidentes: un aviso por ataque, no uno por conexion.
import csv,json,statistics,ipaddress
from pathlib import Path
from collections import defaultdict
AUTH={21,22,23,25,110,143,389,445,465,587,993,995,1433,3306,3389,5432,5900}
SCAN_WIN,SCAN_MIN=60,20            # >=20 destinos/puertos distintos sin respuesta util en 60 s
BRUTE_WIN,BRUTE_AUTH,BRUTE_ANY=120,15,150  # >=15 conexiones a un servicio de acceso en 120 s (>=150 a cualquier puerto)
BEACON_MIN,BEACON_SPAN,BEACON_CV=6,300,0.3 # >=6 conexiones, durante >=5 min, a intervalos regulares
GAP=900                            # 15 min sin alertas parte un incidente
SEV={'lista_negra':3,'baliza':3,'fuerza_bruta':3,'escaneo':2,'modelo':1}
def load_list(path):
 p=Path(path)
 if not p.exists(): return set()
 return {l.split('#')[0].split(',')[0].strip() for l in p.read_text(encoding='utf-8',errors='ignore').splitlines() if l.split('#')[0].strip()}
def special(ip):
 try: a=ipaddress.ip_address(ip);return a.is_multicast or a.is_unspecified or ip.endswith('.255')
 except ValueError: return True
def window_mark(items,win,minimum,distinct):
 # items: lista (t, idx, clave) ordenada por t. Marca los idx de cualquier ventana de 'win' s con >= minimum claves distintas
 out=set();j=0;cnt=defaultdict(int)
 for i,(t,idx,k) in enumerate(items):
  cnt[k]+=1
  while items[j][0]<t-win:
   kk=items[j][2];cnt[kk]-=1
   if cnt[kk]==0: del cnt[kk]
   j+=1
  if (len(cnt) if distinct else i-j+1)>=minimum: out.update(x[1] for x in items[j:i+1])
 return out
def rules(flows,bad=set()):
 alerts=defaultdict(set)  # idx -> {tipos}
 by_src=defaultdict(list);by_svc=defaultdict(list)
 for i,f in enumerate(flows):
  if special(f['dst_ip']): continue
  short=int(f['pkts_fwd'])+int(f['pkts_bwd'])<=3 or not int(f['respondido']) or int(f['rst'])>0 and int(f['pkts_bwd'])<=2
  if short: by_src[f['src_ip']].append((float(f['inicio']),i,(f['dst_ip'],f['dst_port'],f['proto'])))
  by_svc[(f['src_ip'],f['dst_ip'],f['dst_port'],f['proto'])].append((float(f['inicio']),i,i))
  if f['dst_ip'] in bad or f['src_ip'] in bad: alerts[i].add('lista_negra')
 for src,items in by_src.items():
  items.sort()
  for i in window_mark(items,SCAN_WIN,SCAN_MIN,True): alerts[i].add('escaneo')
 for (src,dst,port,pr),items in by_svc.items():
  items.sort();port=int(port)
  lim=BRUTE_AUTH if port in AUTH and pr=='tcp' else BRUTE_ANY
  for i in window_mark(items,BRUTE_WIN,lim,False): alerts[i].add('fuerza_bruta')
  if len(items)>=BEACON_MIN and items[-1][0]-items[0][0]>=BEACON_SPAN:
   gaps=[b[0]-a[0] for a,b in zip(items,items[1:])];m=statistics.mean(gaps)
   if m>=5 and statistics.pstdev(gaps)/m<=BEACON_CV:
    for _,i,_ in items: alerts[i].add('baliza')
 return alerts
def incidents(flows,alerts,model_scores=None,threshold=None):
 if model_scores is not None:
  for i,s in enumerate(model_scores):
   if s>=threshold and not special(flows[i]['dst_ip']): alerts[i].add('modelo')
 by_src=defaultdict(list)
 for i,tipos in alerts.items(): by_src[flows[i]['src_ip']].append((float(flows[i]['inicio']),i,tipos))
 out=[]
 for src,items in by_src.items():
  items.sort();cur=None
  for t,i,tipos in items:
   if cur is None or t-cur['_last']>GAP:
    cur=dict(origen=src,inicio=t,fin=t,_last=t,tipos=defaultdict(int),destinos=defaultdict(int),puertos=set(),flujos=0);out.append(cur)
   f=flows[i];cur['_last']=cur['fin']=max(cur['fin'],float(f['fin']));cur['flujos']+=1;cur['destinos'][f['dst_ip']]+=1;cur['puertos'].add(int(f['dst_port']))
   for k in tipos: cur['tipos'][k]+=1
 res=[]
 for c in out:
  tipos=dict(c['tipos']);sev=max(SEV[k] for k in tipos)
  if len(tipos)>1: sev=3
  solo_modelo=set(tipos)=={'modelo'}
  if solo_modelo and c['flujos']<3: continue  # alerta aislada del modelo: se registra pero no se avisa
  res.append(dict(severidad={3:'ALTA',2:'MEDIA',1:'BAJA'}[sev],origen=c['origen'],tipos=tipos,flujos=c['flujos'],
   destinos=len(c['destinos']),destino_principal=max(c['destinos'],key=c['destinos'].get),puertos=len(c['puertos']),
   ejemplo_puertos=sorted(c['puertos'])[:8],inicio=c['inicio'],duracion_s=round(c['fin']-c['inicio'],1)))
 return sorted(res,key=lambda r:({'ALTA':0,'MEDIA':1,'BAJA':2}[r['severidad']],-r['flujos']))
def read_flows(path): return list(csv.DictReader(open(path,encoding='utf-8-sig')))
EXPLICA={'escaneo':'Barrido de puertos o equipos: alguien busca servicios abiertos.','fuerza_bruta':'Muchos intentos seguidos contra un servicio: posible adivinación de contraseñas o saturación.',
 'baliza':'Conexiones a intervalos regulares al mismo destino: patrón típico de malware que llama a su servidor.','lista_negra':'Comunicación con una IP de la lista de maliciosas.','modelo':'El modelo de RÍO marca estas conexiones como ataque.'}
if __name__=='__main__':
 import sys
 fl=read_flows(sys.argv[1]);a=rules(fl,load_list(Path(sys.argv[1]).parent/'ips_maliciosas.txt'))
 for r in incidents(fl,a): print(json.dumps(r,ensure_ascii=False))
