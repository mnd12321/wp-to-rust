import assert from "node:assert/strict";
import { createHash } from "node:crypto";
// Rehearse the initial allowlist against the first-party projection only.
// Hash recognized snippets only. This test never generates a runtime policy.
export function policy(html,article) {
  const snippets=[...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m=>m[1]);
  const patterns=[
    /^window\.dataLayer=window\.dataLayer\|\|\[\];function gtag\(\)\{dataLayer\.push\(arguments\)\}gtag\('js',new Date\(\)\);gtag\('config','G-[A-Z0-9]{8,16}'\);$/,
    /^window\.dataLayer\.push\(\{'gtm.start':Date\.now\(\),event:'gtm\.js'\}\);$/,
    /^window\._taboola=window\._taboola\|\|\[\];window\._taboola\.push\(\{article:'auto'\}\);$/,
    ...(article?[
      /^\(window\.adsbygoogle=window\.adsbygoogle\|\|\[\]\)\.push\(\{\}\);$/,
      /^window\._taboola\.push\(\{mode:'alternating-thumbnails-a',container:'taboola-below-article-thumbnails',placement:'Below Article Thumbnails',target_type:'mix'\}\);$/,
      /^window\._taboola\.push\(\{flush:true\}\);gtag\('event','view_post',\{'send_to':'G-[A-Z0-9]{8,16}','author_name':"(?:[^"\\<>&]|\\.)*"\}\);if\(window\.matchMedia\('\(max-width: 767px\)'\)\.matches\)document\.querySelector\('aside\[data-related\]'\)\?\.classList\.add\('rel-mobile'\);$/
    ]:[/^window\._taboola\.push\(\{flush:true\}\);$/]),
  ];
  assert.equal(snippets.length,patterns.length);
  assert(snippets.every((s,i)=>patterns[i].test(s)),"unrecognized inline script");
  const hashes=snippets.map(s=>"'sha256-"+createHash("sha256").update(s).digest("base64")+"'");
  return [
    "default-src 'none'", "base-uri 'none'", "object-src 'none'", "frame-ancestors 'none'",
    "script-src 'self' https://www.googletagmanager.com https://pagead2.googlesyndication.com https://cdn.taboola.com "+hashes.join(" "),
    "img-src 'self' data: https://econmingle.com", "font-src 'self'", "style-src 'self' 'unsafe-inline'",
    "frame-src https://www.googletagmanager.com", "connect-src 'self'", "media-src 'self'", "worker-src 'self'",
    "report-uri /__local-csp-reports"
  ].join("; ");
}

export function observe() {
  window.localAudit={shares:0,events:[],warnings:[]};
  document.addEventListener("securitypolicyviolation",e=>window.localAudit.warnings.push(e.effectiveDirective));
  Object.defineProperty(navigator,"share",{configurable:true,value:async()=>window.localAudit.shares++});
  document.addEventListener("click",event=>{
    if(event.target.id==="ssb-share-btn")window.localAudit.events.push("share");
    if(event.target.closest(".rel-mobile a"))window.localAudit.events.push("mobile-link");
    if(event.target.closest("a"))event.preventDefault();
  },true);
}

export async function interactions(page,article,width) {
  assert.deepEqual(await page.evaluate(()=>window.localAudit.warnings),[]);
  if(!article)return;
  await page.locator("#ssb-share-btn").click({position:{x:9,y:17},timeout:4000});
  const recommendations=page.locator("aside[data-related]");
  assert.equal(await recommendations.count(),1);
  await recommendations.locator("a").first().click({timeout:4000});
  const clicks=await page.evaluate(()=>window.localAudit);
  assert.equal(clicks.shares,1);
  assert.deepEqual(clicks.events,width<=767?["share","mobile-link"]:["share"]);
  for(const w of [768,767,1280,390]) {
    await page.setViewportSize({width:w,height:910});
    await page.waitForFunction(m=>document.querySelector("aside[data-related]").classList.contains("rel-mobile")===m,w<=767,{timeout:3500});
    assert.equal(await page.locator(".rel-content-wrap").count(),0);
    assert.equal(await page.locator("#comments").count(),1);
  }
}
