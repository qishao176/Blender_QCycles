# SPDX-License-Identifier: GPL-3.0-or-later
"""Local, explicit selection of trusted Windows binaries. No system-wide scan."""
import queue,threading,tkinter as tk,sys,json,re,zipfile
from tkinter import ttk,filedialog,messagebox
from pathlib import Path
from paths import session
from scan import set_private_device,scan,locate,local_paths,local_sources,curate,API_NAMES,SHADER
from package import build
def variants(row):
    return row.get('variants',[row]) if row.get('ok') else []
def available(data):
    return {(j,r['index'],v['mode']) for j,b in enumerate(data) for r in b['rows'] for v in variants(r)}
def only(data,wanted):
    # Drop unused bundles. Reindexing the source table does not change effect IDs.
    result=[]
    for j,item in enumerate(data):
        rows=[]
        for row in item['rows']:
            ok=[v for v in variants(row)if (j,row['index'],v['mode'])in wanted]
            if not ok:continue
            r=ok[0].copy();r['variants']=ok
            rows.append(r)
        if rows:result.append(dict(item,rows=rows))
    return result
def export_zip(data,chosen,target,custom=None):
    all_ok=available(data)
    if not chosen or not chosen<=all_ok:raise ValueError('请勾选至少一个试渲通过的入口。')
    items=only(data,chosen)
    if custom and not any(d['sha']==SHADER for d in items):
        raise ValueError('使用 GLSL 预设需要选中本机已验证的 Shadertoy 入口。')
    full=chosen==all_ok and [x['sha'] for x in items]==[x['sha'] for x in local_sources()] and len(chosen)==344
    if full:return build(items,target,custom=custom)
    return build(items,target,selected={(j,r['index']) for j,b in enumerate(items) for r in b['rows']},custom=custom)
def shader_files(paths):
    table={}
    for ref in paths:
        p=Path(ref).resolve(strict=True)
        if str(p).startswith('\\\\') or p.suffix.lower()!='.glsl' or p.stat().st_size>65536 or p.stem in table:
            raise ValueError('需要本地 .glsl 文件，名称唯一，每份最多 64 KiB。')
        code=p.read_text('utf-8-sig')
        if not re.search(r'\bvoid\s+mainImage\s*\(',code) or '\0' in code:
            raise ValueError('着色器需要 void mainImage(out vec4 color, in vec2 uv) 入口。')
        table[p.stem]=code
    if len(table)>49:raise ValueError('最多附加 49 个着色器预设。')
    return table
class App:
    def __init__(self,root):
        self.root=root
        root.title('OFX Library   /   本地节点构建器')
        root.geometry('1060x745');root.minsize(850,630)
        self.events=queue.Queue();self.stop=threading.Event();self.busy=False
        self.files=[];self.data=[];self.custom={};self.selection=set()
        self.items={};self.shown=[];self.closed=False
        self.search=tk.StringVar();self.filter=tk.StringVar(value='全部路径')
        self.latest=tk.BooleanVar(value=False)
        self.input_note=tk.StringVar(value='尚未选择插件')
        self.status=tk.StringVar(value='可直接使用成品 ZIP。只有更改插件集合或着色器时，才需要重新构建。')
        self.count=tk.StringVar(value='');self.shader_note=tk.StringVar(value='无附加着色器')
        style=ttk.Style(root)
        style.configure('Treeview',rowheight=26)
        body=ttk.Frame(root,padding=(22,16));body.pack(fill='both',expand=True)
        body.columnconfigure(0,weight=1);body.rowconfigure(6,weight=1)
        title=ttk.Frame(body);title.grid(row=0,column=0,sticky='ew')
        ttk.Label(title,text='OFX Library',font=('Segoe UI Semibold',18)).pack(side='left')
        ttk.Label(title,text='    生成本地 QCycles 节点 ZIP',font=('Microsoft YaHei UI',11)).pack(side='left',pady=(7,0))
        ttk.Label(title,text='Windows x64     /     2.1').pack(side='right')
        ttk.Label(body,text='仅选择可信且允许独立运行的 OFX。扫描会在子进程执行本机代码和 GPU 试渲。不会搜索系统插件目录。').grid(row=1,column=0,sticky='w',pady=(5,9))
        self.actions=[]
        def cmd(parent,text,callback,side='left',guard=True,width=None):
            b=ttk.Button(parent,text=text,command=callback,width=width)
            b.pack(side=side,padx=3)
            if guard:self.actions.append(b)
            return b
        def line(row,pady=(5,5)):
            f=ttk.Frame(body);f.grid(row=row,column=0,sticky='ew',pady=pady);return f
        r=line(2)
        if local_sources():cmd(r,'载入本机开源库',self.local)
        cmd(r,'添加 .ofx 文件',self.choose)
        cmd(r,'添加 .ofx.bundle',self.folder)
        cmd(r,'清空',self.clear)
        self.go=cmd(r,'扫描与试渲',self.start,'right',False,14)
        cmd(r,'查看路径',self.review,'right')
        hold=line(3);ttk.Label(hold,textvariable=self.input_note).pack(side='left')
        self.bar=ttk.Progressbar(hold,length=265);self.bar.pack(side='right',padx=4)
        ttk.Label(body,textvariable=self.status,foreground='#135978',wraplength=800).grid(row=4,column=0,sticky='w',pady=(4,8))
        r=line(5)
        ttk.Label(r,text='筛选  ').pack(side='left')
        ttk.Entry(r,textvariable=self.search,width=24).pack(side='left',padx=(0,6))
        ttk.Combobox(r,textvariable=self.filter,values=('全部路径','GPU','OpenGL','CUDA','OpenCL','CPU','未通过'),width=11,state='readonly').pack(side='left')
        ttk.Checkbutton(r,text='只看最新版',variable=self.latest).pack(side='left',padx=7)
        cmd(r,'取消全部',lambda:self.mark('none'),'right')
        cmd(r,'勾选当前列表',lambda:self.mark('on'),'right')
        cmd(r,'只选当前列表',lambda:self.mark('only'),'right')
        table=ttk.Frame(body);table.grid(row=6,column=0,sticky='nsew',pady=4)
        self.rows=ttk.Treeview(table,columns=('choose','title','version','backend','id','status'),show='headings',selectmode='extended')
        for code,title,w in [('choose','选用',50),('title','效果',170),('version','版本',75),('backend','OFX 接口',128),('id','OpenFX ID',275),('status','试渲',120)]:
            self.rows.heading(code,text=title);self.rows.column(code,width=w,minwidth=45,stretch=code in ('title','id','status'))
        scroll=ttk.Scrollbar(table,command=self.rows.yview)
        self.rows.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y');self.rows.pack(side='left',fill='both',expand=True)
        self.rows.tag_configure('blocked',foreground='#9b352e');self.rows.tag_configure('gpu',foreground='#006450')
        self.rows.bind('<Button-1>',self.click);self.rows.bind('<space>',self.toggle)
        self.rows.bind('<Double-Button-1>',self.detail)
        ttk.Label(body,text='点首列勾选，或用 Ctrl / Shift 多选后按空格。筛选保留勾选项，双击可查详情。试渲通过仅代表本组输出有限、稳定。').grid(row=7,column=0,sticky='w',pady=(6,8))
        r=line(8)
        cmd(r,'自管 GPU 设置',self.private_device,'right')
        cmd(r,'导入 GLSL',self.shaders);cmd(r,'移除预设',lambda:self.set_shaders({}))
        ttk.Label(r,textvariable=self.shader_note).pack(side='left',padx=6)
        r=line(9,pady=(10,0))
        cmd(r,'生成新 ZIP',self.save,'right',True,15)
        cmd(r,'导出扫描记录',self.save_scan,'right')
        ttk.Label(r,textvariable=self.count,font=('Microsoft YaHei UI',10,'bold')).pack(side='left')
        for var in (self.search,self.latest,self.filter):var.trace_add('write',self.redraw)
        root.protocol('WM_DELETE_WINDOW',self.close)
        self.redraw();root.after(70,self.poll)
    def set_files(self,paths):
        if self.busy:return
        unique=[];seen=set()
        for f in paths:
            path,sha=locate(f)
            if sha not in seen:unique.append(path);seen.add(sha)
        if len(unique)>64:raise ValueError('每包最多关联 64 份本地二进制。')
        self.files=unique;self.data=[];self.items={};self.selection.clear()
        names='、'.join(x.stem for x in unique)
        self.input_note.set(f'{len(unique)} 个文件    '+(names[:51]+'…' if len(names)>51 else names))
        self.status.set('点击「查看路径」核对清单，然后点击「扫描与试渲」。'if unique else '请选择本地 Win64 插件。')
        self.bar['value']=0;self.redraw()
    def local(self):
        try:self.set_files(local_paths())
        except Exception as e:messagebox.showerror('本机路径不匹配',str(e))
    def choose(self):
        paths=filedialog.askopenfilenames(title='选择允许在通用宿主运行的 Win64 OFX',filetypes=[('OpenFX','*.ofx')])
        if paths:
            try:self.set_files(self.files+list(paths))
            except Exception as e:messagebox.showerror('未添加',str(e))
    def folder(self):
        path=filedialog.askdirectory(title='指定单个 .ofx.bundle 或 Contents / Win64')
        if path:
            try:self.set_files(self.files+[path])
            except Exception as e:messagebox.showerror('未添加',str(e))
    def clear(self):
        self.search.set('');self.latest.set(False);self.filter.set('全部路径');self.set_files([]);self.set_shaders({})
    def review(self):
        if not self.files:return
        view=tk.Toplevel(self.root);view.title('本次扫描范围')
        log=tk.Text(view,width=104,height=24,wrap='char',padx=12,pady=12)
        log.pack(fill='both',expand=True);log.insert('end','\n\n'.join(map(str,self.files)));log.configure(state='disabled')
    def set_shaders(self,data):
        self.custom=data
        self.shader_note.set((str(len(data))+' 个本地预设，只写入所选 Shadertoy 节点')if data else '无附加着色器')
    def shaders(self):
        paths=filedialog.askopenfilenames(title='选择你信任的 Shadertoy GLSL',filetypes=[('GLSL','*.glsl')])
        if paths:
            try:self.set_shaders(shader_files(paths))
            except Exception as e:messagebox.showerror('未导入',str(e))
    def start(self):
        if self.busy:
            self.stop.set();self.status.set('取消中，等待当前子进程结束。');return
        files=list(self.files)
        if not files:return messagebox.showinfo('请先选文件','请添加可信的 Win64 OFX 文件或包目录。')
        if not messagebox.askokcancel('启动本机试渲',f'即将运行 {len(files)} 个本地文件。请确认已核对路径、信任来源且有权使用。进程隔离无法防御恶意代码。\n\n不安装插件，不改用户偏好。'):return
        self.set_files(files);self.busy=True;self.stop.clear()
        for b in self.actions:b.configure(state='disabled')
        self.go.configure(text='取消扫描')
        def worker():
            try:
                wd=session('builder')
                result=[]
                for j,path in enumerate(files):
                    if self.stop.is_set():raise InterruptedError()
                    def progress(i,n,name):
                        self.events.put(('step',(j+(i+1)/n,f'{j+1}/{len(files)}    {path.stem}    {i+1}/{n}    {name}')))
                    self.events.put(('step',(j,'正在枚举 '+path.stem)))
                    raw=scan(path,progress,self.stop.is_set,tmpdir=wd)
                    result.append(curate(raw))
                self.events.put(('done',result))
            except Exception as e:self.events.put(('error',str(e)))
        threading.Thread(target=worker,daemon=False).start()
    def poll(self):
        while not self.events.empty():
            kind,v=self.events.get()
            if kind=='step':
                if not self.stop.is_set():
                    self.status.set(v[1]);self.bar['maximum']=len(self.files);self.bar['value']=v[0]
                continue
            self.busy=False
            for b in self.actions:b.configure(state='normal')
            self.go.configure(text='扫描与试渲')
            if self.stop.is_set():self.status.set('扫描已取消。未生成 ZIP。');self.bar['value']=0
            elif kind=='error':self.status.set('扫描已停止。'+v)
            else:self.populate(v)
        if not self.closed:self.root.after(70,self.poll)

    def populate(self,data):
        self.data=data;self.items={};self.selection=available(data)
        latest={}
        total=0
        for j,b in enumerate(data):
            for row in b['rows']:
                total+=1;uid=row['uid']
                if row['ok']:latest[uid]=max(latest.get(uid,[]),row['version'])
                for v in variants(row)or [dict(row,mode=-1)]:
                    k=(j,row['index'],v['mode'])
                    self.items[k]=v
        self.top=latest
        self.bar['value']=self.bar['maximum']
        self.status.set(f'已扫描 {total} 个效果版本。保留 {len(self.selection)} 个可勾选入口。已核验库会自动排除未验证或只直通的分支。')
        self.redraw()
    def redraw(self,*args):
        terms=self.search.get().casefold().split();route=self.filter.get()
        self.shown=[];self.rows.delete(*self.rows.get_children())
        for k,row in self.items.items():
            j,i,mode=k
            title=row['title'];uid=row['uid'];version='.'.join(map(str,row['version']))
            backend=API_NAMES[mode] if mode>=0 else '—'
            latest=self.top.get(uid)==row['version']
            if self.latest.get() and not latest:continue
            if route=='GPU'and mode<=0:continue
            if route=='未通过'and mode!=-1:continue
            if route not in ('GPU','全部路径','未通过')and not backend.startswith(route):continue
            text=' '.join([title,uid,version,backend,Path(self.data[j]['path']).stem,row['category'],('GPU'if mode>0 else '')]).casefold()
            if not all(t in text for t in terms):continue
            values=['☑'if k in self.selection else '☐'if mode>=0 else '—',title,version+(''if latest else ' 旧'),backend,uid,'作者声明'if mode==5 else '通过'if mode>=0 else row['why']]
            self.rows.insert('','end',iid=str(len(self.shown)),values=values,tags=('blocked'if mode==-1 else 'gpu'if mode else 'plain',))
            self.shown.append(k)
        self.refresh()
    def refresh(self):
        self.count.set(f'已选 {len(self.selection)} 项，含 {sum(k[2]>0 for k in self.selection)} 项 GPU    /    当前显示 {len(self.shown)} 项')
    def mark(self,action):
        if action!='on':self.selection.clear()
        if action!='none':self.selection.update(k for k in self.shown if k[2]>=0)
        self.redraw()
    def toggle(self,event=None,ids=None):
        ids=list(ids if ids is not None else self.rows.selection())
        keys=[(row,self.shown[int(row)])for row in ids if self.shown[int(row)][2]>=0]
        on=any(k not in self.selection for _,k in keys)
        for item,k in keys:
            if on:self.selection.add(k)
            else:self.selection.discard(k)
            self.rows.set(item,'choose','☑'if on else '☐')
        self.refresh()
        return 'break'
    def click(self,event):
        if self.rows.identify_column(event.x)=='#1':
            key=self.rows.identify_row(event.y)
            if key:return self.toggle(ids=[key])
    def detail(self,event):
        cid=self.rows.identify_row(event.y)
        if not cid or self.rows.identify_column(event.x)=='#1':return
        k=self.shown[int(cid)];r=self.items[k]
        label=r['title']+'    /    '+(API_NAMES[k[2]]if k[2]>=0 else '未通过')
        extra='\n'.join(r.get('device',[])+r.get('missing',[]))
        msg=f"{r['uid']}    v{'.'.join(map(str,r['version']))}\n{r['category']}\n\n{r['description'][:320]}\n\n{r['why']}\n{extra}\n\n{self.data[k[0]]['path']}"
        messagebox.showinfo(label,msg)
    def private_device(self):
        items=list(self.rows.selection())
        if self.busy or len(items)!=1:return messagebox.showinfo('选择一个入口','请选择一行使用主存图像的插件。已核验库无需设置。')
        k=self.shown[int(items[0])]
        j,i,mode=k
        if mode not in (0,5):return messagebox.showinfo('无需更改','此入口已使用 OFX 设备接口，或未通过试渲。')
        if self.data[j]['sha'] in {x['sha'] for x in local_sources()}:return messagebox.showinfo('无需更改','本机已核验库的设备策略已固定。')
        text='请确认插件作者说明该效果自行使用 GPU 计算，仍从主存收发图像。启用后 SDK 按 GPU 调度，设备错误不会自动回退。此选项不能加速纯 CPU 插件。' if mode==0 else '确认此效果实际仅在 CPU 上计算，并恢复 CPU 声明。'
        if not messagebox.askokcancel('设备声明 · '+self.items[k]['title'],text):return
        try:self.change_device(k)
        except ValueError as e:messagebox.showerror('未更改',str(e))
    def change_device(self,k):
        j,i,mode=k
        set_private_device(self.data[j],i,mode==0)
        key=(j,i,5 if mode==0 else 0)
        self.items[key]=self.items.pop(k)
        if k in self.selection:self.selection.remove(k);self.selection.add(key)
        self.status.set('已更改 SDK 设备策略。主存图像模式无法代插件证明 GPU 运算。')
        self.redraw()
    def save(self):
        if not self.selection:return messagebox.showinfo('未选择','勾选所需的节点入口。')
        if self.custom and not messagebox.askokcancel('确认着色器','请仅使用自己信任的 GLSL。首次选择预设时由插件编译，编译失败会中止当次求值。'):return
        target=filedialog.asksaveasfilename(title='另存为新 ZIP，已有文件不会被覆盖',defaultextension='.zip',initialfile='qx_ofx_custom.zip',filetypes=[('Blender Extension','*.zip')])
        if not target:return
        try:
            key=export_zip(self.data,self.selection,Path(target),self.custom)
            with zipfile.ZipFile(target) as built:
                count = len(json.loads(built.read("nodes.json"))["nodes"])
            self.status.set('已生成  '+key+'  ·  '+str(count)+' 个节点入口')
            messagebox.showinfo('已完成',key+'\n'+target+'\n\n可在 QCycles 的扩展菜单选择「从磁盘安装」。请保留原 OFX 路径。')
            return key
        except Exception as e:messagebox.showerror('未生成',str(e))
    def save_scan(self):
        if not self.data:return messagebox.showinfo('需要扫描记录','请先完成试渲。')
        path=filedialog.asksaveasfilename(title='保存本机扫描记录，包含本地路径',defaultextension='.json',initialfile='ofx_scan.json')
        if not path:return
        try:
            with Path(path).open('x',encoding='utf8')as f:json.dump(self.data,f,ensure_ascii=False,allow_nan=False,indent=1)
            self.status.set('已保存本机扫描记录。')
        except Exception as e:messagebox.showerror('未导出',str(e))
    def close(self):
        self.closed=True;self.stop.set();self.root.destroy()
if __name__=='__main__':
    root=tk.Tk();App(root);root.mainloop()
