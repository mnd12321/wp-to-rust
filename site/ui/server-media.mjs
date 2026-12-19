// The dashboard owns uploads. Disable Gutenberg's optional WASM codecs and HEIC interception.
export const detectClientSideMediaSupport=()=>({supported:false,reason:"Rust server processes media"});
export const isHeicCanvasSupported=()=>false;
export const isHeicFile=async()=>false;
export const store=null;
export function MediaUploadProvider(){throw Error("내장 미디어 변환기는 비활성화되어 있습니다. 미디어 추가를 사용하세요.")}
