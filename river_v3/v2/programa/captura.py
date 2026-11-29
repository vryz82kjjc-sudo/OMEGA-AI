# CAPTURA v5: convierte trafico de red en flujos (una fila por conversacion) con las variables que usa RIO.
# Uso:  python captura.py archivo.pcap [archivo2.pcapng ...] -o datos/flujos.csv
#       python captura.py --vivo --minutos 30 [--interfaz "Ethernet"] -o datos/flujos.csv   (requiere permisos de administrador)
# Solo lee cabeceras de paquetes; no guarda el contenido de las comunicaciones.
import argparse,csv,math,sys,time
from pathlib import Path
IDLE=120.0  # segundos sin paquetes para cerrar un flujo
FEATURES=['Flow Duration','Total Length of Fwd Packets','Fwd Packet Length Max','Fwd Packet Length Mean','Bwd Packet Length Mean',
 'Flow IAT Mean','Flow IAT Max','Fwd IAT Total','Fwd IAT Mean','Fwd IAT Max','Fwd Header Length','Max Packet Length',
 'Packet Length Mean','Packet Length Std','Packet Length Variance','Average Packet Size','Avg Fwd Segment Size','Subflow Fwd Bytes','Subflow Bwd Bytes']
META=['inicio','fin','src_ip','src_port','dst_ip','dst_port','proto','pkts_fwd','pkts_bwd','bytes_fwd','bytes_bwd','syn','synack','rst','fin_flag','respondido']

import struct
class Pkt:
 # paquete minimo extraido de una captura: lo que necesita Builder
 __slots__=('time','src','dst','sport','dport','proto','ihl','tot','dataofs','flags','v6')
def _parse_ip(buf,t,linktype):
 off=0
 if linktype==1:  # Ethernet (+VLAN)
  if len(buf)<14: return None
  et=struct.unpack('!H',buf[12:14])[0];off=14
  while et in (0x8100,0x88a8) and len(buf)>=off+4: et=struct.unpack('!H',buf[off+2:off+4])[0];off+=4
  if et not in (0x0800,0x86DD): return None
 elif linktype==113:  # Linux cooked (SLL)
  if len(buf)<16: return None
  et=struct.unpack('!H',buf[14:16])[0];off=16
  if et not in (0x0800,0x86DD): return None
 elif linktype==276:  # Linux cooked v2
  if len(buf)<20: return None
  et=struct.unpack('!H',buf[0:2])[0];off=20
  if et not in (0x0800,0x86DD): return None
 elif linktype==0:  # loopback BSD
  off=4
 elif linktype not in (101,12,228,229): return None  # raw IP
 b=buf[off:]
 if len(b)<20: return None
 p=Pkt();p.time=t;v=b[0]>>4
 if v==4:
  p.v6=False;p.ihl=b[0]&15;p.tot=struct.unpack('!H',b[2:4])[0];pr=b[9]
  p.src='.'.join(map(str,b[12:16]));p.dst='.'.join(map(str,b[16:20]));l4=b[p.ihl*4:]
  if struct.unpack('!H',b[6:8])[0]&0x1fff: pr=-1  # fragmento: sin puertos
 elif v==6:
  if len(b)<40: return None
  import ipaddress
  p.v6=True;p.ihl=10;p.tot=struct.unpack('!H',b[4:6])[0];pr=b[6]
  p.src=str(ipaddress.IPv6Address(b[8:24]));p.dst=str(ipaddress.IPv6Address(b[24:40]));l4=b[40:]
 else: return None
 p.dataofs=None;p.flags=None
 if pr==6 and len(l4)>=14:
  p.proto='tcp';p.sport,p.dport=struct.unpack('!HH',l4[:4]);p.dataofs=l4[12]>>4;p.flags=l4[13]
 elif pr==17 and len(l4)>=4:
  p.proto='udp';p.sport,p.dport=struct.unpack('!HH',l4[:4])
 else: p.proto=str(pr if pr>=0 else 'frag');p.sport=p.dport=0
 return p
def read_capture(path):
 # lee .pcap y .pcapng sin dependencias
 with open(path,'rb') as f:
  magic=f.read(4)
  if magic in (b'\xd4\xc3\xb2\xa1',b'\xa1\xb2\xc3\xd4',b'\x4d\x3c\xb2\xa1',b'\xa1\xb2\x3c\x4d'):
   e='<' if magic in (b'\xd4\xc3\xb2\xa1',b'\x4d\x3c\xb2\xa1') else '>';nano=magic in (b'\x4d\x3c\xb2\xa1',b'\xa1\xb2\x3c\x4d')
   hdr=f.read(20);lt=struct.unpack(e+'I',hdr[16:20])[0]&0xffff
   while True:
    h=f.read(16)
    if len(h)<16: break
    s,us,incl,_=struct.unpack(e+'IIII',h);d=f.read(incl)
    p=_parse_ip(d,s+us/(1e9 if nano else 1e6),lt)
    if p: yield p
  elif magic==b'\x0a\x0d\x0d\x0a':
   f.seek(0);ifaces=[];e='<'
   while True:
    h=f.read(8)
    if len(h)<8: break
    bt=struct.unpack(e+'I',h[:4])[0]
    if bt==0x0A0D0D0A:
     bom=f.read(4);e='<' if bom==b'\x4d\x3c\x2b\x1a' else '>';bl=struct.unpack(e+'I',h[4:8])[0];f.read(bl-12);ifaces=[];continue
    bl=struct.unpack(e+'I',h[4:8])[0];body=f.read(bl-8)
    if bt==1:  # interfaz
     lt=struct.unpack(e+'H',body[:2])[0];res=1e6;o=8
     while o+4<=len(body)-4:
      code,ln=struct.unpack(e+'HH',body[o:o+4])
      if code==0: break
      if code==9: v=body[o+4];res=(2**(v&0x7f)) if v&0x80 else 10**v
      o+=4+((ln+3)//4)*4
     ifaces.append((lt,res))
    elif bt==6:  # paquete mejorado
     iid,th,tl,cap=struct.unpack(e+'IIII',body[:16]);lt,res=ifaces[iid] if iid<len(ifaces) else (1,1e6)
     p=_parse_ip(body[20:20+cap],((th<<32)|tl)/res,lt)
     if p: yield p
    elif bt==3:  # paquete simple
     lt,res=ifaces[0] if ifaces else (1,1e6);p=_parse_ip(body[4:],0.0,lt)
     if p: yield p
  else: raise ValueError('%s no parece un archivo .pcap ni .pcapng'%path)
def from_scapy(pkt):
 from scapy.layers.inet import IP,TCP,UDP
 from scapy.layers.inet6 import IPv6
 ip=pkt.getlayer(IP) or pkt.getlayer(IPv6)
 if ip is None: return None
 p=Pkt();p.time=float(pkt.time);p.src,p.dst=ip.src,ip.dst;p.v6=not isinstance(ip,IP)
 if p.v6: p.ihl=10;p.tot=int(ip.plen)
 else: p.ihl=ip.ihl;p.tot=int(ip.len)
 l4=ip.getlayer(TCP) or ip.getlayer(UDP);p.dataofs=p.flags=None
 if l4 is not None and isinstance(l4,TCP): p.proto='tcp';p.sport,p.dport=int(l4.sport),int(l4.dport);p.dataofs=int(l4.dataofs or 5);p.flags=int(l4.flags)
 elif l4 is not None: p.proto='udp';p.sport,p.dport=int(l4.sport),int(l4.dport)
 else: p.proto=str(getattr(ip,'proto',getattr(ip,'nh','ip')));p.sport=p.dport=0
 return p
class Flow:
 __slots__=('key','t0','t1','last_fwd','fwd','bwd','times','hdr_fwd','syn','synack','rst','fin','closed')
 def __init__(s,key,t):
  s.key=key;s.t0=s.t1=t;s.last_fwd=None;s.fwd=[];s.bwd=[];s.times=[];s.hdr_fwd=0;s.syn=s.synack=s.rst=s.fin=0;s.closed=False
 def add(s,t,fwd,plen,hlen,flags):
  s.times.append(t);s.t1=t
  if fwd: s.fwd.append((t,plen));s.hdr_fwd+=hlen
  else: s.bwd.append(plen)
  if flags is not None:
   if flags&0x02 and not flags&0x10: s.syn+=1
   if flags&0x02 and flags&0x10: s.synack+=1
   if flags&0x04: s.rst+=1;s.closed=True
   if flags&0x01: s.fin+=1
   if s.fin>=2: s.closed=True
 def row(s):
  us=1e6;f=[p for _,p in s.fwd];b=s.bwd;allp=f+b;n=len(allp)
  iat=[(y-x)*us for x,y in zip(s.times,s.times[1:])];ft=[t for t,_ in s.fwd];fiat=[(y-x)*us for x,y in zip(ft,ft[1:])]
  mean=lambda v:sum(v)/len(v) if v else 0.0
  m=mean(allp);var=sum((x-m)**2 for x in allp)/(n-1) if n>1 else 0.0
  src,sp,dst,dp,pr=s.key
  feats=[(s.t1-s.t0)*us,sum(f),max(f) if f else 0,mean(f),mean(b),mean(iat),max(iat) if iat else 0,sum(fiat),mean(fiat),max(fiat) if fiat else 0,
   s.hdr_fwd,max(allp) if allp else 0,m,math.sqrt(var),var,sum(allp)/n if n else 0,mean(f),sum(f),sum(b)]
  meta=[round(s.t0,6),round(s.t1,6),src,sp,dst,dp,pr,len(f),len(b),sum(f),sum(b),s.syn,s.synack,s.rst,s.fin,int(len(b)>0)]
  return meta+[round(x,4) for x in feats]
class Builder:
 def __init__(s,out):
  s.flows={};s.w=csv.writer(out);s.w.writerow(META+FEATURES);s.n=0;s.last_sweep=0
 def emit(s,k):
  s.w.writerow(s.flows.pop(k).row());s.n+=1
 def packet(s,p):
  if p is None: return
  t=p.time;sp,dp,pr=p.sport,p.dport,p.proto
  k=(p.src,sp,p.dst,dp,pr);kr=(p.dst,dp,p.src,sp,pr)
  fl=s.flows.get(k) or s.flows.get(kr)
  if fl is not None and (t-fl.t1>IDLE or fl.closed and pr=='tcp' and (p.flags or 0)&0x02):
   s.emit(fl.key);fl=None
  if fl is None: fl=s.flows[k]=Flow(k,t)
  fwd=(p.src,sp)==(fl.key[0],fl.key[1])
  if p.v6: hl=40;plen=p.tot
  else: hl=p.ihl*4;plen=p.tot-hl
  if pr=='tcp': th=(p.dataofs or 5)*4;hl+=th;plen-=th
  elif pr=='udp': hl+=8;plen-=8
  fl.add(t,fwd,max(0,plen),hl,p.flags)
  if t-s.last_sweep>30:
   s.last_sweep=t
   for kk in [kk for kk,f in s.flows.items() if t-f.t1>IDLE]: s.emit(kk)
 def close(s):
  for k in list(s.flows): s.emit(k)
def main():
 ap=argparse.ArgumentParser(description='Convierte trafico de red en flujos para RIO')
 ap.add_argument('pcaps',nargs='*');ap.add_argument('-o','--salida',default='datos/flujos.csv')
 ap.add_argument('--vivo',action='store_true');ap.add_argument('--minutos',type=float,default=10);ap.add_argument('--interfaz')
 a=ap.parse_args()
 if not a.vivo and not a.pcaps: ap.error('indica uno o mas archivos .pcap/.pcapng, o --vivo')
 out=Path(a.salida);out.parent.mkdir(parents=True,exist_ok=True)
 with open(out,'w',newline='') as f:
  B=Builder(f)
  if a.vivo:
   try: from scapy.all import sniff
   except ImportError: sys.exit('La captura en directo necesita scapy: pip install scapy  (Windows: instala tambien Npcap, https://npcap.com).\nAlternativa sin dependencias: graba con Wireshark o tcpdump y ejecuta  python captura.py archivo.pcapng')
   print('Capturando %g minutos%s... (Ctrl+C para parar antes)'%(a.minutos,' en '+a.interfaz if a.interfaz else ''),flush=True)
   try: sniff(iface=a.interfaz,prn=lambda k:B.packet(from_scapy(k)),store=False,timeout=a.minutos*60)
   except KeyboardInterrupt: pass
   except (PermissionError,OSError,RuntimeError) as ex:
    sys.exit('Sin permiso para capturar paquetes (%s).\nEjecuta como administrador (Windows) o con sudo (Linux/macOS),\no graba con Wireshark/tcpdump y convierte el archivo:  python captura.py archivo.pcapng'%ex)
  for p in a.pcaps:
   n=0
   for pkt in read_capture(p): B.packet(pkt);n+=1
   print('  %s: %d paquetes IP'%(p,n),flush=True)
  B.close()
 print('Flujos guardados: %d en %s'%(B.n,out))
if __name__=='__main__': main()
