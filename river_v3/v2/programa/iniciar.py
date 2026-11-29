import subprocess,sys,time
from pathlib import Path
root=Path(__file__).resolve().parent
def install():
 req=str(root/'requirements.txt');venv=sys.prefix!=getattr(sys,'base_prefix',sys.prefix)
 tries=[[]] if venv else [['--user'],[]]
 for extra in tries:
  r=subprocess.run([sys.executable,'-m','pip','install','-q',*extra,'-r',req])
  if r.returncode==0: return
 sys.exit('\nNo se pudieron instalar numpy y lightgbm automaticamente.\n'
  'Solucion recomendada (entorno virtual):\n'
  '  python -m venv .venv\n  Windows: .venv\\Scripts\\activate    Linux/macOS: source .venv/bin/activate\n'
  '  pip install -r requirements.txt\n  python iniciar.py\n')
try: import numpy,lightgbm  # noqa  (scapy NO hace falta aqui: solo para capturar en directo)
except ImportError:
 print('Instalando dependencias (solo la primera vez)...',flush=True);install()
p=subprocess.Popen([sys.executable,'-u',str(root/'evolution.py')])
try:
 time.sleep(3)
 if p.poll() is not None: raise RuntimeError('EVOLUTION no pudo arrancar; comprueba que el puerto 8080 esta libre')
 subprocess.run([sys.executable,'-u',str(root/'river.py')]+sys.argv[1:],check=True)
finally:
 p.terminate();p.wait()
