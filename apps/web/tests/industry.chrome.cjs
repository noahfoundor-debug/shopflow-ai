/* Optional browser regression. Run with Node, installed Chrome and playwright-core on NODE_PATH. */
const {chromium} = require("playwright-core");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const http = require("node:http");

const server = http.createServer((request,response)=>{
  const route = request.url.split("?")[0];
  if (route!=="/" && !/^\/(src\/[a-z0-9]+\.js|styles.css)$/.test(route))
    return response.writeHead(404).end();
  const type = route==="/" ? "text/html" : route.endsWith(".js") ? "text/javascript" : "text/css";
  response.setHeader("content-type",type+";charset=utf-8");
  response.end(fs.readFileSync(path.join(__dirname,"..",route==="/" ? "index.html" : route)));
});

async function synthetic(page,slot) {
  const png = await page.evaluate(slot=>{
    const c=document.createElement("canvas");
    c.width=900;
    c.height=1600;
    const g=c.getContext("2d");
    g.fillStyle="#aecac9";
    g.fillRect(0,0,900,1600);
    g.fillStyle="#234";
    g.fillRect(100,600,700,400);
    g.fillStyle="white";
    g.font="44px sans-serif";
    g.fillText("模拟/测试占位 "+slot,120,800);
    return c.toDataURL().split(",")[1];
  },slot);
  return {name:slot+".png",mimeType:"image/png",buffer:Buffer.from(png,"base64")};
}

server.listen(0,"127.0.0.1",async()=>{
  let browser;
  try {
    browser=await chromium.launch({channel:"chrome",args:["--disable-gpu"]});
    const page=await browser.newPage({reducedMotion:"reduce"});
    page.setDefaultTimeout(6000);
    const errors=[];
    page.on("pageerror",e=>errors.push(e.message));
    const btn=name=>page.getByRole("button",{name,exact:true});
    const url="http://127.0.0.1:"+server.address().port+"/";
    await page.goto(url+"?mock=1");
    const {industries}=await import("../src/slots.js");
    for (const tag of ["火锅","洗浴中心","奶茶店","电影院","博物馆"]) {
      const category = [...industries].find(([,c])=>c.tag===tag)[0];
      const config = industries.get(category);
      await page.fill("#industrySearch",config.tag);
      assert.equal(await page.inputValue("#shopCategory"),category);
      await page.selectOption("#industryGroup",config.group);
      await page.selectOption("#shopCategory",category);
      assert.equal(await page.innerText("#slotHint"),config.hint);
      assert.equal(await page.innerText("#templateGrid"),"");
      assert(await page.isHidden("#studioSection"));
      assert(await page.isDisabled("#confirmButton"));
      assert(await page.isDisabled("#submitBatch"));
      assert(!await page.isChecked("#rightsConfirm"));
      await page.fill("#shopName","测试"+config.name);
      await page.click("#shopSubmit");
      await page.click("#reloadShopButton");
      await page.locator("#shopSummary").getByText(new RegExp("品类："+tag)).waitFor();
      if (tag==="奶茶店") assert.equal(category,"t_199eec74851643639037f9e60a27f917");
      const template=config.batch.at(-1) || {id:"demo-overview",slots:["general"]};
      if (!config.batch.length) {
        await page.getByText(/该行业暂未开通模板/).first().waitFor();
        await page.click("#genericDemo");
      }
      await page.getByText("添加模板").last().click();
      await page.locator("#previewMeta").getByText("confirmable: false").waitFor();
      assert((await page.innerText("#studioSubtitle")).includes(template.id+"@1"));
      assert((await page.innerText("#missingSummary")).includes("缺"));
      assert(await page.isDisabled("#demoBatch"));
      await page.setInputFiles("#photoFile",await synthetic(page,template.slots[0]));
      assert(await page.isDisabled("#uploadSubmit"));
      await page.check("#rightsConfirm");
      for (const slot of template.slots) {
        await page.selectOption("#photoCategory",slot);
        await page.setInputFiles("#photoFile",await synthetic(page,slot));
        await page.click("#uploadSubmit");
        await page.waitForFunction(()=>!document.querySelector("#photoFile").value);
      }
      await page.click("#demoBatch");
      await page.getByLabel("人工结论").selectOption("yes");
      await btn("提交审核").click();
      await page.getByText(/人工审核 通过/).waitFor();
      await page.getByLabel("模拟身份").selectOption("delivery");
      await btn("正式交付").click();
      const [download]=await Promise.all([page.waitForEvent("download"),btn("下载 MP4").click()]);
      assert.equal(await download.failure(),null);
      await download.delete();
      console.log(tag,template.id,"mock download OK");
      if (tag==="火锅") {
        for (const next of ["博物馆","火锅"]) {
          await page.click("#correctCategory");
          await page.fill("#industrySearch",next);
          await page.click("#shopSubmit");
          await page.locator("#shopSummary").getByText(new RegExp("品类："+next)).waitFor();
          assert(await page.isHidden("#studioSection"));
          assert(await page.isDisabled("#confirmButton"));
          if (next==="博物馆") {
            await page.getByText(/素材库保留 4 张/).waitFor();
            assert(!(await page.innerText("body")).includes("锅底"));
          } else await page.locator("#photoCount").getByText("(4)").waitFor();
        }
      }
      await page.click("#resetShopButton");
    }
    assert.deepEqual(errors,[]);
  } catch (error) {
    console.error(error);
    process.exitCode=1;
  } finally {
    await browser?.close();
    server.close();
  }
});
