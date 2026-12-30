import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { pathToFileURL, fileURLToPath } from "node:url";
import { join } from "node:path";
import { test } from "node:test";
import { JSDOM } from "jsdom";

// Exercise the actual production bundle with a mocked IPC layer, without ROMs.
test("platform count and random preview survive rapid navigation; A launches once; X/Y/B correct", async () => {
  const root = fileURLToPath(new URL("../dist/", import.meta.url));
  const html = readFileSync(join(root,"index.html"),"utf8");
  const dom = new JSDOM(html,{url:"https://ugee.test/",pretendToBeVisual:true});
  const w = dom.window;
  const globals = ["window","document","HTMLElement","HTMLButtonElement","HTMLInputElement","HTMLTextAreaElement","HTMLSelectElement","HTMLImageElement","HTMLVideoElement","DOMParser","Option","MutationObserver","navigator","localStorage"];
  const saved = new Map(globals.map(key => [key,Object.getOwnPropertyDescriptor(globalThis,key)]));
  for (const key of globals) Object.defineProperty(globalThis,key,{value:key==="window"?w:key==="document"?w.document:w[key],configurable:true,writable:true});
  const fetchBefore = globalThis.fetch;
  globalThis.fetch = async () => new Response("<theme/>",{status:200});
  w.HTMLMediaElement.prototype.play = async function(){};
  w.HTMLMediaElement.prototype.pause = function(){};
  w.HTMLMediaElement.prototype.load = function(){};
  w.HTMLElement.prototype.scrollIntoView = function(){};
  w.requestAnimationFrame = () => 0;
  w.setInterval = () => 0;
  w.confirm = () => {throw Error("A must not show an extra browser confirmation")};
  const el = id => w.document.getElementById(id);
  const calls = [];
  const makePlatform = (id, count) => ({stableKey:id,id,name:id,manufacturer:null,hardware:null,group:null,themeId:id,romPathTemplate:"/roms/"+id,romDirectory:"/roms/"+id,gamelistPath:"/roms/"+id+"/gamelist.xml",gamelistGenerated:false,acceptedExtensions:[".bin"],romFileCount:count,emulatorCount:1,coreCount:1,emulators:[{id:"libretro",cores:["fixture-core"]}]});
  const platforms = [makePlatform("Alpha",4),makePlatform("Beta",8),makePlatform("Gamma",12)];
  const makeEntry = (originalIndex=0) => ({originalIndex,kind:"game",name:"Synthetic "+originalIndex,path:"fixture.bin",hasImage:false,hasVideo:true,hasMarquee:false,hasFanart:false});
  let resolveBeta;
  let releaseStart;
  w.__TAURI_INTERNALS__={invoke:async (cmd,args={})=>{
    calls.push([cmd,args]);
    if(cmd==="app_info")return {version:"0.1.0"};
    if(cmd==="get_installation_info")return {rootDirectory:"/test",systemsPath:"/test/config/systems",settingsPath:"/test/config/settings",configFilesFound:true,source:"fixture",romsDirectoryExists:true,romsDirectory:"/roms"};
    if(cmd==="load_platform_catalog")return {platformCount:3,platforms,lastSelectedPlatformKey:"Alpha",romsDirectory:"/roms",romsDirectoryExists:true,distinctEmulators:1};
    if(cmd==="load_platform_games"){
      const p=platforms.find(p=>p.stableKey===args.platformKey);
      const result={platformId:p.id,gamelistPath:p.gamelistPath,catalogGameCount:p.romFileCount,page:1,pageSize:40,totalEntries:p.romFileCount,totalPages:1,entries:[makeEntry()],previewVideoIndices:[99]};
      if(p.id==="Beta") return new Promise(resolve=>{resolveBeta=()=>resolve(result)});
      return result;
    }
    if(cmd==="load_game_details")return {...makeEntry(args.entryIndex),name:args.platformKey+" synthetic "+args.entryIndex,mediaAssets:[],videoDataUrl:"data:video/mp4;base64,"+args.platformKey,imageDataUrl:null,screenshotDataUrl:null,fanartDataUrl:null};
    if(cmd==="load_input_profiles")return {profiles:[],sourceFile:null};
    if(cmd==="remember_platform_selection")return null;
    if(cmd==="load_game_carousel_assets"||cmd==="list_game_sessions")return [];
    if(cmd==="start_game_session")return new Promise(resolve=>{releaseStart=()=>resolve({session:{id:1,processId:123},persistenceWarning:null})});
    throw new Error("Unexpected IPC "+cmd);
  }};
  const wait=async f=>{for(let i=0;i<80;i++){if(f())return;await new Promise(r=>setTimeout(r,10));}throw Error("Timed out: "+el("console-game-count").textContent+" "+el("console-platform-name").textContent+" "+el("toast")?.textContent)};
  const key=k=>w.dispatchEvent(new w.KeyboardEvent("keydown",{key:k,bubbles:true,cancelable:true}));
  try{
    const src=html.match(/<script[^>]+src="([^"]+)"/)[1];
    await import(pathToFileURL(join(root,src)).href);
    await wait(()=>el("game-video").getAttribute("src")?.endsWith("Alpha"));
    assert.equal(el("console-game-count").textContent,"04");
    key("ArrowDown");
    assert.equal(el("console-game-count").textContent,"08");
    await wait(()=>Boolean(resolveBeta));
    key("ArrowDown");
    assert.equal(el("console-game-count").textContent,"12");
    await wait(()=>el("game-video").getAttribute("src")?.endsWith("Gamma"));
    resolveBeta();
    await new Promise(r=>setTimeout(r,30));
    assert.equal(el("console-game-count").textContent,"12");
    assert.ok(el("game-video").getAttribute("src").endsWith("Gamma"));
    assert.ok(calls.some(([cmd,args])=>cmd==="load_game_details"&&args.entryIndex===99));
    key("Enter");
    await wait(()=>!el("console-launch-toggle").disabled && calls.some(([cmd,args])=>cmd==="load_game_details"&&args.platformKey==="Gamma"&&args.entryIndex===0));
    key("x"); assert.equal(el("launch-panel").hidden,false);
    key("Escape"); assert.equal(el("launch-panel").hidden,true);
    key("y"); assert.equal(el("console-menu-drawer").hidden,false);
    key("Escape"); assert.equal(el("console-menu-drawer").hidden,true);
    key("Enter"); key("Enter");
    await wait(()=>Boolean(releaseStart));
    const launches=calls.filter(([cmd])=>cmd==="start_game_session");
    assert.equal(launches.length,1);
    assert.equal(launches[0][1].platformKey,"Gamma");
    assert.equal(launches[0][1].entryIndex,0);
    assert.equal(launches[0][1].coreId,"fixture-core");
    releaseStart(); await wait(()=>!el("console-launch-toggle").disabled);
    key("Escape"); assert.equal(el("workspace").dataset.consoleScreen,"platforms");
    assert.ok(el("console-theme-brand").src.endsWith("ugee-symbol-transparent.webp"));
  } finally {
    globalThis.fetch=fetchBefore;
    w.close();
    for(const [key,descriptor] of saved) if(descriptor) Object.defineProperty(globalThis,key,descriptor); else delete globalThis[key];
  }
});
