#!/usr/bin/env python3
"""Build the Rust reader for QNX 6.5 and run it on QNX/QEMU with the unit's own libc.

Host:  test-reader-rs-qnx.py --toolchain CHECKOUT --firmware K4525_ROOT --context CTX --output DIR
CHECKOUT is luka-dev/qnx65-armv7-toolchain. Everything else happens in one container; the
factory libc and pipe are read from the firmware there and are not written to DIR.
"""
import argparse,hashlib,importlib.util,json,os,shutil,subprocess,sys,tempfile,threading,time
from pathlib import Path
HERE=Path(__file__).resolve().parent
REPO=HERE.parents[2]
RG=REPO/'MU1427/route-guidance'
CRATE=HERE.parent/'src/reader-rs'
T='/opt/qnx650/target/qnx6/armle-v7'
LIBC='485e2a5061f3e8d7cc9b7de54cb1f4387fe20ade5e0179ecefbbeebaf91be6bc'
WRAP=['-D%s=fault_%s'%(n,n) for n in ('read','write','waitpid','rename','fopen')]
CFLAGS=['--target=armv7-none-eabi','-D__QNXNTO__','-D__QNX__','-D__ARM__','-D__LITTLEENDIAN__','--sysroot=/opt/qnx650/target/qnx6','-isystem','/opt/qnx650/target/qnx6/usr/include','-march=armv7-a','-mfloat-abi=softfp','-mno-unaligned-access','-fno-short-enums','-fno-builtin','-fno-stack-protector','-std=c99','-O2','-Wall','-Wextra']
def sha(b):return hashlib.sha256(b).hexdigest()
def load(name,path):
 spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

def host(a):
 docker=['docker','--context',a.context];image='mu1367-reader-rs'
 recipe=(a.toolchain/'Dockerfile').read_text()+(HERE.parent/'tools/reader-rs.Dockerfile').read_text()
 subprocess.run([*docker,'buildx','build','--builder',a.builder or a.context,'--load','--platform','linux/amd64','--build-context','qemu-fixture='+str(a.toolchain/'tests/qemu'),'--target','reader-rs','-t',image,'-f','-',str(a.toolchain)],input=recipe,text=True,check=True)
 a.output.mkdir(parents=True)
 subprocess.run([*docker,'run','--rm','--platform','linux/amd64','-v',str(REPO)+':/repo:ro','-v',str(a.firmware.resolve())+':/firmware:ro','-v',str(a.output.resolve())+':/out',image,'python3','/repo/'+str(Path(__file__).resolve().relative_to(REPO)),'--inside'],check=True)

# Debian's clang lowers struct clears/copies in the C baseline to ARM run-time helpers that
# neither the factory libc nor this link provides. Rust brings its own (compiler_builtins).
AEABI="""#include <string.h>
#define A(n) void __aeabi_memclr##n(void *d,size_t c){memset(d,0,c);} \\
 void __aeabi_memset##n(void *d,size_t c,int v){memset(d,v,c);} \\
 void __aeabi_memcpy##n(void *d,const void *s,size_t c){memcpy(d,s,c);}
A() A(4) A(8)
"""

def cc(source,obj,*extra):subprocess.run(['clang',*CFLAGS,*extra,'-c',str(source),'-o',str(obj)],check=True)
def ld(out,*objs):
 lib=T+'/lib';subprocess.run(['arm-unknown-nto-qnx6.5.0eabi-ld','-m','armnto','-Qy','--dynamic-linker','/usr/lib/ldqnx.so.2','-L'+lib,lib+'/crt1.o',lib+'/crti.o',lib+'/crtbegin.o',*map(str,objs),str(Path(out).parent/'aeabi.o'),'-lc',lib+'/crtend.o',lib+'/crtn.o','-o',str(out)],check=True)
def cargo(work,name,*args,**env):
 # The patched libc changes Cargo.lock, so build a copy.
 crate=work/'crate'
 if not crate.exists():shutil.copytree(CRATE,crate,ignore=shutil.ignore_patterns('target'))
 subprocess.run(['cargo','build','--release','--target',str(crate/'armv7-unknown-nto-qnx650.json'),'-Z','json-target-spec','-Z','build-std=core','--config','patch.crates-io.libc.path="/opt/rust/libc-qnx65"','--target-dir',str(work/name),*args],cwd=crate,check=True,env=dict(os.environ,**env))
 return work/name/'armv7-unknown-nto-qnx650/release/rgi-observer'

def boot(work,smoke,reader,fault,libc,pipe,snapshot):
 """One QNX boot running the C reader's own QNX smoke test. Returns the serial log."""
 work.mkdir()
 for name,data in (('c4-smoke',smoke),('rgi-observer',reader),('fault-reader',fault),('libc.so.3',libc),('pipe',pipe),('snapshot.bin',snapshot)):(work/name).write_bytes(data)
 for n in ('startup-virt','libstartup.a','devc-serdebug','u-boot.bin'):shutil.copy2('/opt/qemu-fixture/'+n,work/n)
 shutil.copy2(T+'/boot/sys/procnto-smp',work/'procnto-smp')
 source=(RG/'test-observer-qnx.py').read_text()
 template=source.split("(work / 'test.build').write_text('''",1)[1].split("''')",1)[0]
 assert '/w/libstartup.a' in template and '\nrgi-observer\n' in template
 template=template.replace('/w/',str(work)+'/').replace('\nrgi-observer\n','\n[+raw]\nrgi-observer\nfault-reader\n[-raw]\n')
 (work/'test.build').write_text(template)
 env=dict(os.environ,MKIFS_PATH=':'.join([str(work),*(T+p for p in ('/boot/sys','/bin','/sbin','/lib','/lib/dll','/usr/lib'))]))
 r=subprocess.run(['mkifs','test.build','ifs.bin'],cwd=work,env=env,capture_output=True,text=True)
 if r.returncode or not (work/'ifs.bin').exists():raise RuntimeError('mkifs: '+(r.stdout+r.stderr)[-3000:])
 (work/'fat').mkdir();(work/'ifs.bin').rename(work/'fat/ifs.bin')
 p=subprocess.Popen(['qemu-system-arm','-M','virt','-m','256','-cpu','cortex-a15','-bios',str(work/'u-boot.bin'),'-drive','file=fat:rw:%s,format=raw,media=disk'%(work/'fat'),'-nic','none','-display','none','-serial','stdio'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
 log=bytearray();threading.Thread(target=lambda:[log.extend(b) for b in iter(lambda:p.stdout.read1(4096),b'')],daemon=True).start()
 def expect(token,at,seconds):
  end=time.monotonic()+seconds
  while time.monotonic()<end and p.poll() is None:
   pos=log.find(token,at)
   if pos>=0:return pos+len(token)
   time.sleep(.05)
  raise RuntimeError('missing %r in: %s'%(token,log.decode(errors='replace')[-3000:]))
 def send(b):p.stdin.write(b);p.stdin.flush()
 try:
  at=expect(b'Hit any key to stop autoboot:',0,40);send(b'\n');at=expect(b'=> ',at,20)
  for c in (b'virtio scan\n',b'fatload virtio 0:1 0x40200000 ifs.bin\n'):send(c);at=expect(b'=> ',at,20)
  send(b'go 0x40200000\n');expect(b'@@C4-END@@',at,120)
 finally:p.kill();p.wait()
 return log.decode(errors='replace')

def inside():
 out=Path('/out');work=Path(tempfile.mkdtemp());observer=load('observer',RG/'build-observer.py');sys.path.insert(0,str(RG))
 fixtures=load('fixtures',RG/'test-rgi-publication.py')
 firmware=Path('/firmware');libc=observer.firmware_file(firmware,'proc/boot/libc.so.3');assert sha(libc)==LIBC,'MU1367 K4525 firmware required'
 pipe=observer.firmware_file(firmware,'sbin/pipe')
 (work/'aeabi.c').write_text(AEABI);cc(work/'aeabi.c',work/'aeabi.o');cc(HERE/'reader-faults.c',work/'faults.o');cc(RG/'release/qnx-smoke.c',work/'base.o','-Dmain=baseline_main');cc(HERE/'reader-qnx.c',work/'smoke.o');ld(work/'smoke',work/'smoke.o',work/'base.o')
 src=HERE.parent/'src/reader/reader.c'
 cc(src,work/'c.o');ld(work/'c',work/'c.o');cc(src,work/'cf.o',*WRAP);ld(work/'c-fault',work/'cf.o',work/'faults.o')
 rust=cargo(work,'target');again=cargo(work,'target-again')
 fault=cargo(work,'target-faults','--features','faults',RUSTFLAGS='-C link-arg=%s'%(work/'faults.o'))
 binaries={'c':((work/'c').read_bytes(),(work/'c-fault').read_bytes()),'rust':(rust.read_bytes(),fault.read_bytes())}
 result={'factory_libc_sha256':sha(libc),'factory_pipe_sha256':sha(pipe),'reproducible':rust.read_bytes()==again.read_bytes(),'on_unit_validated':False}
 (out/'rgi-observer').write_bytes(binaries['rust'][0]);(out/'rgi-observer').chmod(0o755)
 snapshot=fixtures.snapshot([(1,0x5201,fixtures.route()),(2,0x5202,fixtures.maneuver())])
 def run(kind):
  reader,faulty=binaries[kind];r=result[kind]={'sha256':sha(reader),'size':len(reader)}
  try:
   r['imports_verified']=observer.verify(reader,libc)
   log=boot(work/('boot-'+kind),(work/'smoke').read_bytes(),reader,faulty,libc,pipe,snapshot)
   (out/(kind+'-qemu.log')).write_text(log);r['passed']='READER_RECOVERY_QNX_PASS' in log
  except Exception as e:r.update(passed=False,error=str(e))
 threads=[threading.Thread(target=run,args=(k,)) for k in binaries]
 for t in threads:t.start()
 for t in threads:t.join()
 result['passed']=result['reproducible'] and all(result[k]['passed'] for k in binaries)
 text=json.dumps(result,indent=2)+'\n';(out/'result.json').write_text(text);print(text);return not result['passed']

if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
 p.add_argument('--inside',action='store_true',help=argparse.SUPPRESS)
 for n in ('toolchain','firmware','output'):p.add_argument('--'+n,type=Path)
 p.add_argument('--context',default='default',help='Docker context');p.add_argument('--builder',help='buildx builder (default: same name)')
 a=p.parse_args()
 if a.inside:raise SystemExit(inside())
 if not (a.toolchain and a.firmware and a.output):p.error('--toolchain, --firmware and --output are required')
 host(a)
