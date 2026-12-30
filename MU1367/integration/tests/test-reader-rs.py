#!/usr/bin/env python3
"""Run the C reader's process tests against the Rust port, and compare both directly.

Needs clang, cargo and a JDK; no OEM file. The unmodified mailbox/freshness Java classes
are the consumer; only LiveBridge and LaneEvidence (need the stock JAR) are stand-ins.
`--implementation c` runs the same suite on reader.c, as the baseline for this harness.
"""
import argparse,importlib.util,json,os,random,re,shutil,struct,subprocess,sys,tempfile,time,unittest
from pathlib import Path
HERE=Path(__file__).resolve().parent
SRC=HERE.parent/'src/reader/reader.c'
CRATE=HERE.parent/'src/reader-rs'
RG=HERE.parents[2]/'MU1427/route-guidance'
spec=importlib.util.spec_from_file_location('reader_tests',HERE/'test-reader.py')
base=importlib.util.module_from_spec(spec);spec.loader.exec_module(base)
fixtures=base.original.f.fixtures
CC=['clang','-std=c99','-O2','-Wall','-Wextra','-Werror']
WRAP=['-D%s=fault_%s'%(n,n) for n in ('read','write','waitpid','rename','fopen')]
JAVA=['MailboxReader','LiveModel','LaneData','FeedRecovery','RoadName','GuidanceEvidence','BuildInfo']

def cargo(target,*args,**env):
 subprocess.run(['cargo','build','--release','--locked','--quiet','--manifest-path',str(CRATE/'Cargo.toml'),'--target-dir',str(target),*args],check=True,env=dict(os.environ,**env))
 return target/'release/rgi-observer'

def build(out,kind):
 """Production, fault, short-window and low-ceiling binaries of one implementation."""
 shim=out/'faults.o'
 subprocess.run(['clang','-std=c99','-O2','-c',str(HERE/'reader-faults.c'),'-o',str(shim)],check=True)
 limits={'fault':{},'window':{'RESTART_WINDOW_MS':1500},'ceiling':{'RESTART_WINDOW_MS':1500,'MAX_TOTAL_RESTARTS':2}}
 made={'binary':out/(kind+'-reader')}
 if kind=='c':
  subprocess.run(CC+[str(SRC),'-o',str(made['binary'])],check=True)
 else:
  shutil.copy2(cargo(out/'target'),made['binary'])
 for name,values in limits.items():
  made[name]=out/(kind+'-'+name)
  if kind=='c':
   obj=out/'fault.o'
   subprocess.run(CC+['-D%s=%du'%v for v in values.items()]+WRAP+['-c',str(SRC),'-o',str(obj)],check=True)
   subprocess.run(CC+[str(obj),str(shim),'-o',str(made[name])],check=True)
  else:
   env={'RUSTFLAGS':'-C link-arg='+str(shim)}
   if 'RESTART_WINDOW_MS' in values:env['READER_TEST_WINDOW_MS']=str(values['RESTART_WINDOW_MS'])
   if 'MAX_TOTAL_RESTARTS' in values:env['READER_TEST_MAX_TOTAL']=str(values['MAX_TOTAL_RESTARTS'])
   shutil.copy2(cargo(out/'target-faults','--features','faults',**env),made[name])
 return made

class Reader(base.Reader):
 @classmethod
 def setUpClass(cls):
  cls.temp=tempfile.TemporaryDirectory(prefix='mu1367-reader-rs-');cls.base=Path(cls.temp.name)
  made=build(cls.base,ARGS.implementation)
  cls.binary,cls.fault=made['binary'],made['fault'];cls.windowed=made
  cls.cp=str(cls.base/'classes')
  sources=[*(HERE.parent/'src/guidance'/(n+'.java') for n in JAVA),*sorted((HERE/'reader-rs').glob('*.java')),RG/'release/TestMailbox.java']
  subprocess.run([str(ARGS.java/'bin/javac'),'-nowarn','-d',cls.cp,*map(str,sources)],check=True)
 def bridge(self):
  p=subprocess.Popen([str(ARGS.java/'bin/java'),'-cp',self.cp,'com.cpmap.rgi.ReaderProbe',str(self.out)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
  def stop():
   p.stdin.close();self.assertEqual(p.wait(timeout=4),0);p.stdout.close()
  self.addCleanup(stop)
  def poll(now):
   p.stdin.write(str(now)+'\n');p.stdin.flush();line=p.stdout.readline().strip()
   self.assertTrue(line,'Java probe exited');return list(map(int,line.split(',')))
  return poll
 def test_production_budget_constants(self):
  if ARGS.implementation=='c':return super().test_production_budget_constants()
  text=(CRATE/'src/observe.rs').read_text();c=SRC.read_text()
  for name in ('DEADLINE_MS','STALE_MS','HEARTBEAT_MS','BACKOFF_MS','MAX_RESTARTS'):
   mine=re.search(r'const %s: \w+ = ([\d_]+);'%name,text).group(1).replace('_','')
   self.assertEqual(mine,re.search(r'#define %s (\d+)u'%name,c).group(1),name)
  self.assertIn('option_env!("READER_TEST_WINDOW_MS"), 600_000)',text)
  self.assertIn('option_env!("READER_TEST_MAX_TOTAL"), 64)',text)
 def test_test_overrides_do_not_reach_the_production_build(self):
  if ARGS.implementation=='c':self.skipTest('Rust build only')
  made=cargo(self.base/'target-override',READER_TEST_WINDOW_MS='1',READER_TEST_MAX_TOTAL='1')
  self.assertEqual(made.read_bytes(),self.binary.read_bytes())
 def test_blocked_worker_deadline_exits_without_restart_loop(self):
  base.Reader.test_blocked_worker_deadline_exits_without_restart_loop(self)

class Differential(unittest.TestCase):
 """Same source file at the same time: published bytes must match, except nonce and serial."""
 @classmethod
 def setUpClass(cls):
  cls.temp=tempfile.TemporaryDirectory(prefix='mu1367-reader-diff-');out=Path(cls.temp.name)
  cls.binaries={'c':out/'c','rust':out/'rust'}
  subprocess.run(CC+[str(SRC),'-o',str(cls.binaries['c'])],check=True)
  shutil.copy2(cargo(out/'target'),cls.binaries['rust'])
 @classmethod
 def tearDownClass(cls):cls.temp.cleanup()
 def setUp(self):
  t=tempfile.TemporaryDirectory(prefix='mu1367-diff-');self.addCleanup(t.cleanup)
  self.work=Path(t.name);self.source=self.work/'source'
  self.procs={k:subprocess.Popen([str(b),'serve',str(self.source),str(self.work/k)]) for k,b in self.binaries.items()}
  for p in self.procs.values():self.addCleanup(lambda p=p:(p.kill(),p.wait()))
 def mail(self,k):
  try:b=(self.work/k/'latest.bin').read_bytes()
  except FileNotFoundError:return None
  return b[:12]+b[16:24]+b[32:]
 def agree(self,predicate,label):
  end=time.monotonic()+4
  while time.monotonic()<end:
   c,r=self.mail('c'),self.mail('rust')
   if c is not None and c==r and predicate(c):return
   time.sleep(.01)
  self.fail('%s: C and Rust mailboxes differ or did not settle: %r %r'%(label,c and c[:28],r and r[:28]))
 def put(self,data):
  tmp=self.work/'tmp';tmp.write_bytes(data);tmp.replace(self.source)
 def test_published_records_match(self):
  kind=lambda n:lambda b:b[12]==n
  self.agree(kind(2),'missing source')
  route=fixtures.route()
  for last in (1,2,15,16,17,40):
   blob=fixtures.snapshot([(i,0x5201,route) for i in range(max(1,last-15),last+1)],last=last)
   self.put(blob);self.agree(lambda b:b[12]==1 and struct.unpack_from('<I',b,40)[0]==last,'sequence %d'%last)
  bad=bytearray(blob);bad[0]^=1
  for data,detail in ((bytes(bad),4),(blob[:-1],3),(b'',3)):
   self.put(data);self.agree(lambda b:b[12]==2 and b[16]==detail,'invalid detail %d'%detail)
  self.source.unlink();self.agree(lambda b:b[12]==2 and b[16]==1,'removed source')
  status={}
  for k,p in self.procs.items():
   p.terminate();self.assertEqual(p.wait(timeout=4),0)
   text=(self.work/k/'status.txt').read_text()
   status[k]=re.sub(r'(polls|valid|invalid|worker_pid|phase|build)=\S+',r'\1=*',text)
  self.agree(lambda b:b[12:20]==struct.pack('<II',5,1),'end');self.assertEqual(status['c'],status['rust'])
  modes={k:sorted((f.name,oct(f.stat().st_mode)) for f in (self.work/k).iterdir()) for k in self.procs}
  self.assertEqual(modes['c'],modes['rust'])
 def test_command_line_exit_codes_match(self):
  d=self.work/'cli';d.mkdir()
  cases=[[],['serve'],['serve','relative','x'],['run','/x','y','0'],['run','/x','y','601'],['run','/x','y','1x'],['bogus','/x','y'],['stop',str(d/'missing')],['serve','/x',str(d)]]
  for args in cases:
   codes=[subprocess.run([str(b),*args],capture_output=True,timeout=5,cwd=d).returncode for b in self.binaries.values()]
   self.assertEqual(codes[0],codes[1],args)

if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__)
 p.add_argument('--java',type=Path,required=True,help='JDK home')
 p.add_argument('--implementation',choices=('rust','c'),default='rust')
 p.add_argument('--output',type=Path,required=True);ARGS=p.parse_args()
 base.ARGS=base.original.ARGS=ARGS;load=unittest.defaultTestLoader.loadTestsFromTestCase
 suite=unittest.TestSuite([load(Reader)]+([load(Differential)] if ARGS.implementation=='rust' else []))
 result=unittest.TextTestRunner(verbosity=2).run(suite)
 report={'passed':result.wasSuccessful(),'implementation':ARGS.implementation,'tests':result.testsRun,'skipped':len(result.skipped),'on_unit_validated':False}
 ARGS.output.write_text(json.dumps(report,indent=2)+'\n');raise SystemExit(not result.wasSuccessful())
