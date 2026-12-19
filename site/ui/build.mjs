import {build} from "esbuild";
import {fileURLToPath} from "node:url";
import {dirname,resolve} from "node:path";
const base=dirname(fileURLToPath(import.meta.url));
await build({
 absWorkingDir:base,entryPoints:{desk:"src.jsx"},outdir:resolve(base,"../dist/assets"),
 alias:{"@wordpress/upload-media":resolve(base,"server-media.mjs")},bundle:true,platform:"browser",target:["es2022"],jsx:"automatic",minify:true,charset:"utf8",
 legalComments:"inline",define:{"process.env.NODE_ENV":'"production"',global:"globalThis"},
 logLevel:"info",loader:{".woff2":"dataurl",".svg":"dataurl",".png":"dataurl",".gif":"dataurl"}
});
