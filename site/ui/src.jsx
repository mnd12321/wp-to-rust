import React from "react";
import {createRoot} from "react-dom/client";
import Posts from "./posts.jsx";
import Discussions from "./discussions.jsx";
import {Library} from "./library.jsx";
import EditorPage from "./editor.jsx";
import "@wordpress/components/build-style/style.css";
import "@wordpress/block-editor/build-style/style.css";
import "./desk.css";
const root=createRoot(document.getElementById("editor"));
const path=location.pathname.replace(/\/$/,"");
const edit=/^\/desk\/edit\/([1-9][0-9]*)$/.exec(path);
const heading=edit?"글 편집":path==="/desk/new"?"새 글 쓰기":path==="/desk/media"?"미디어":path==="/desk/comments"?"댓글 관리":"글 관리";
document.title=heading+" ‹ 이콘밍글 편집실";
root.render(path==="/desk/comments"?<Discussions/>:path==="/desk/media"?<Library/>:edit||path==="/desk/new"?<EditorPage id={edit?.[1]}/>:<Posts/>);

import "./writing.css";
