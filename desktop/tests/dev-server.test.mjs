import assert from "node:assert/strict";
import { test } from "node:test";
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { fileURLToPath } from "node:url";
const entry = fileURLToPath(new URL("../scripts/dev-server.mjs", import.meta.url));
const launch=()=>{
  const child=spawn(process.execPath,[entry],{stdio:["ignore","pipe","pipe"],windowsHide:true});
  let output="";
  child.stdout.on("data",chunk=>output+=chunk);
  child.stderr.on("data",chunk=>output+=chunk);
  const result=new Promise(resolve=>child.on("exit",code=>resolve({code,output})));
  return {child,result,get output(){return output}};
};
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
test("Vite reuses own server, refuses foreign server without killing it", {timeout:30000}, async()=>{
  const first=launch();
  try {
    let ready=false;
    for(let i=0;i<80;i++){
      try{ const res=await fetch("http://127.0.0.1:1420/__ugee_dev_owner",{signal:AbortSignal.timeout(500)});if(res.ok && /^[a-f0-9]{64}$/.test(await res.text())){ready=true;break;} }catch{}
      if(first.child.exitCode!==null)break;
      await sleep(150);
    }
    assert.equal(ready,true,first.output);
    const second=await launch().result;
    assert.equal(second.code,0,second.output);
    assert.match(second.output,/Reutilizando/);
    assert.equal(first.child.exitCode,null);
  } finally {
    first.child.kill(); await first.result;
  }
  const foreign=createServer((_req,res)=>res.end("foreign"));
  await new Promise((resolve,reject)=>{foreign.once("error",reject);foreign.listen(1420,"127.0.0.1",resolve)});
  try{
    const second=await launch().result;
    assert.equal(second.code,1,second.output);
    assert.match(second.output,/Porta 1420 ocupada/);
    assert.equal(await(await fetch("http://127.0.0.1:1420/")).text(),"foreign");
  }finally{await new Promise(resolve=>foreign.close(resolve));}
});
