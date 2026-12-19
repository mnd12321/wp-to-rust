// Exercises the same media picker the article and search tabs share.
import assert from "node:assert/strict";
import { studio } from "./studio.mjs";

await studio(async({page,width,audit})=>{
  page.setDefaultTimeout(6500);
  const button=(name,from=page)=>from.getByRole("button",{name,exact:true});
  await page.goto("/desk/new");
  await button("검색 최적화").click();
  await page.getByText(/공통 이미지가 사용됩니다/).waitFor();
  const card=page.locator(".discover-preview");
  const ratios=card.getByRole("group",{name:"대표 이미지 비율"});
  async function upload(w,h,first=false){
    const data=await page.evaluate(([w,h])=>{
      const canvas=document.createElement("canvas");
      canvas.width=w;canvas.height=h;
      const g=canvas.getContext("2d");
      const gradient=g.createLinearGradient(0,0,0,h);
      gradient.addColorStop(0,"#063269");
      gradient.addColorStop(1,"#299593");
      g.fillStyle=gradient;g.fillRect(0,0,w,h);
      g.strokeStyle="#fff";g.lineWidth=4;
      g.strokeRect(14,14,w-28,h-28);
      g.fillStyle="#fff";g.textAlign="center";
      g.font="bold 55px sans-serif";g.fillText("가로 화면 확인",w/2,h/2+18);
      return canvas.toDataURL("image/png").split(",")[1];
    },[w,h]);
    await button(first?"대표 이미지 설정":"사진 교체").click();
    const dialog=page.getByRole("dialog",{name:"대표 이미지",exact:true});
    await dialog.locator('input[type="file"]').setInputFiles({
      name:"예시-"+w+"-"+h+".png",mimeType:"image/png",buffer:Buffer.from(data,"base64")
    });
    await dialog.getByText("1장 선택됨").waitFor();
    await button("대표 이미지 설정",dialog).click();
    await dialog.waitFor({state:"hidden"});
    await card.getByText(w+" × "+h+" px").waitFor();
    await card.scrollIntoViewIfNeeded();
    assert.deepEqual(await card.locator("img").evaluate(async img=>{
      await img.decode();return [img.naturalWidth,img.naturalHeight];
    }),[w,h]);
  }
  await upload(1200,250,true);
  await card.getByText(/30만 화소/).waitFor();
  await ratios.waitFor();
  await upload(1280,720);
  assert.equal(await ratios.count(),0);
  assert.equal(await card.locator(".notice").count(),0);
  await upload(800,800);
  await card.getByText(/1,200px/).waitFor();
  // Keep an actively used panel open when crossing into split view.
  await button("검색 최적화").focus();
  for(const pixels of [320,375,768,1024,1440]){
    await width(pixels);
    for(const [label,fit] of [["원본 비율","contain"],["16:9 미리보기","cover"]]){
      await button(label,ratios).click();
      assert.equal(await card.locator("img").evaluate(img=>getComputedStyle(img).objectFit),fit);
      assert.ok(await card.evaluate(el=>el.scrollWidth<=el.clientWidth));
    }
    if(pixels===320)await audit("mobile cover advice");
    if(process.env.ECON_DRY_PICTURE==="1"&&pixels===320)await card.screenshot({path:".local/dev/logs/cover-sample.png"});
  }
  await button("글 설정").click();
  await button("제거",page.locator(".settings-pane")).click();
  await button("검색 최적화").click();
  await page.getByText(/공통 이미지가 사용됩니다/).waitFor();
  assert.equal(await card.count(),0);
  console.log("Discover media selection, size boundaries, 5 widths, original framing and removal OK");
});
