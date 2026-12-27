// Runs only inside a disposable offline sandbox. Nothing listens on a host port.
import {chromium} from "playwright-core";
import {createServer} from "node:http";
import {readFileSync,realpathSync,existsSync,statSync} from "node:fs";
import {resolve,extname} from "node:path";
import {once} from "node:events";
import {execFileSync} from "node:child_process";

const types={".html":"text/html; charset=utf-8",".js":"text/javascript",".mjs":"text/javascript",".css":"text/css",".svg":"image/svg+xml",".png":"image/png",".json":"application/json",".jpg":"image/jpeg",".woff2":"font/woff2"};
export async function preview(job){
 const cwd=resolve("/work/repo",job.folder);
 if(cwd!=="/work/repo"&&!cwd.startsWith("/work/repo/"))throw Error("目录无效");
 if(existsSync(cwd+"/package.json")&&JSON.parse(readFileSync(cwd+"/package.json","utf8")).scripts?.build){
   execFileSync("npm",["run","build"],{cwd,env:{...process.env,CI:"true",npm_config_offline:"true"},timeout:90000,stdio:["ignore","pipe","pipe"]});
 }
 const root=["dist","build","out","."].map(n=>resolve(cwd,n)).find(p=>existsSync(p+"/index.html"));
 if(!root)throw Error("找不到 index.html 或构建产物 dist、build、out");
 const server=createServer((req,res)=>{
   try{
     const path=decodeURIComponent(new URL(req.url,"http://localhost").pathname);
     const full=realpathSync(resolve(root,"."+(path==="/"?"/index.html":path)));
     if(!full.startsWith(root+"/")||statSync(full).size>12*1024*1024)throw Error();
     res.setHeader("Content-Type",types[extname(full)]||"application/octet-stream");
     res.end(readFileSync(full));
   }catch{res.writeHead(404).end()}
 });
 server.listen(0,"127.0.0.1");await once(server,"listening");
 let browser;
 try {
   const origin="http://127.0.0.1:"+server.address().port;
   browser=await chromium.launch({executablePath:"/usr/bin/chromium",headless:true,timeout:24000,args:["--disable-dev-shm-usage","--disable-gpu","--disable-crash-reporter","--renderer-process-limit=2"]});
   const report=[];
   for(const [width,height] of [[1280,800],[390,844]]){
     const page=await browser.newPage({viewport:{width,height},serviceWorkers:"block",acceptDownloads:false});
     const errors=[];
     page.on("pageerror",err=>{if(errors.length<5)errors.push(err.message.slice(0,250))});
     await page.route("**/*",route=>route.request().url().startsWith(origin+"/")?route.continue():route.abort());
     await page.goto(origin,{timeout:12000,waitUntil:"load"});
     await page.waitForTimeout(500);
     const metrics=await page.evaluate(()=>({title:document.title.slice(0,150),overflow:document.documentElement.scrollWidth>innerWidth,empty:!document.body.innerText.trim()&&!document.querySelector("svg,canvas,img,video")}));
     const image=await page.screenshot({type:"jpeg",quality:72,timeout:8000,animations:"disabled"});
     report.push({...metrics,errors,width,height,image:image.toString("base64")});
     await page.close();
   }
   return report;
 }finally{if(browser)await browser.close();server.close()}
}
