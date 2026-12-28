from pathlib import Path
import shutil,zipfile,json,subprocess
w=Path(__file__).resolve().parent
out=w/'dist'
src=out/'Source'
src.mkdir(exist_ok=True,parents=True)
licenses={}
u=w/'upstream'
licenses['SPlisHSPlasH 3.0.0 '+subprocess.check_output(['git','rev-parse','HEAD'],cwd=u).decode().strip()]=(u/'LICENSE').read_text()
for lib in (w/'b/extern').glob('*/src/Ext_*/LICENSE'):
 licenses[lib.parent.name+' '+subprocess.check_output(['git','rev-parse','HEAD'],cwd=lib.parent).decode().strip()]=lib.read_text('utf8','replace')
assert len(licenses)==4
for lib in (u/'extern/eigen').glob('COPYING.*'):
 licenses['Eigen '+lib.name]=lib.read_text('utf8','replace')
licenses['tinyexpr']=(u/'extern/tinyexpr/LICENSE').read_text()
licenses['partio']=next((u/'extern/partio').rglob('Partio.h')).read_text('utf8','replace').split('*/')[0]+'*/'
licenses['zlib']=(u/'extern/zlib/src/zlib.h').read_text().split('*/')[0]+'*/'
licenses['RSA Data Security, Inc. MD5 Message-Digest Algorithm']=(u/'extern/md5/md5.cpp').read_text('utf8','replace').split('*/')[0]+'*/'
(w/'THIRD_PARTY.txt').write_text('\n\n'.join(title+'\n'+body for title,body in licenses.items()),'utf8')
with zipfile.ZipFile(out/'qx_sph.zip','w',zipfile.ZIP_DEFLATED) as z:
 for f in ('__init__.py','nodes.json','blender_manifest.toml','worker.exe','THIRD_PARTY.txt'):
  z.write(w/f,f)
  if f!='worker.exe':shutil.copy2(w/f,src/f)
for f in ('worker.cc','QX_wire.hh','native.cmd','compile.cmd','pack.py'):
 shutil.copy2(w/f,src/f)
print(list(licenses.keys())[:4])
