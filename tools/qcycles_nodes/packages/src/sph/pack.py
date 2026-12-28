from pathlib import Path
import shutil,zipfile,json,subprocess
w=Path(__file__).resolve().parent
out=w/'dist'
src=out/'Source'
src.mkdir(exist_ok=True,parents=True)
manifest="""schema_version = "1.0.0"
id = "qx_sph"
version = "0.1.0"
name = "SPH · SPlisHSPlasH"
tagline = "WCSPH particle steps and replay with sampled boundaries"
maintainer = "Local research"
type = "add-on"
blender_version_min = "5.3.0"
license = ["SPDX:GPL-3.0-or-later"]
platforms = ["windows-x64"]
"""
(w/'blender_manifest.toml').write_text(manifest,'utf8')
nodes=dict(id="qx_sph",version="0.1.0",protocol=1,platform="windows-x64",worker="worker.exe",dependencies={},
           menu_label="SPH · 内部运算",budget_mb=128,worker_memory_mb=1536,timeout_ms=15000,
           nodes=[dict(id=k,template="mesh_point",label='WCSPH '+k,description='Internal operator for the SPH group') for k in ('step','replay')])
(w/'nodes.json').write_text(json.dumps(nodes,ensure_ascii=False,indent=2),'utf8')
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
