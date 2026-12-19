// Chromium can classify a tab icon as "other". Never permit arbitrary external requests.
const urls=new Set([32,192,180,270].map(n=>
  "https://econmingle.com/wp-content/uploads/2024/08/cropped-cropped-econmingle-"+n+"x"+n+".jpg"));
export function iconRequest(req){
  return req.method()==="GET" && ["image","other"].includes(req.resourceType()) && urls.has(req.url());
}
