// Reject a fresh navigation or a synthetic lifecycle event. The original
// document must survive a genuine trip away and back without another GET.
export function restoredDocument(start,end,loads,events) {
  const expected=[
    ["pageshow",true,false],["pagehide",true,true],["pageshow",true,true],
  ];
  return Number.isFinite(start) && start>0 && start===end && loads===1 &&
    JSON.stringify(events)===JSON.stringify(expected);
}

// A return is a separate opportunity for a view. Never let its
// request fill in a missing initial view, an author or a missing location.
export function lifetime(article, attributed, end, beforeShow = null) {
  const views = Number(attributed);
  const events = Number(attributed && article);
  const valid = (row, expected) =>
    row.views === expected && row.locations === expected &&
    row.articles === events && row.authors === events;
  if (beforeShow !== null && !valid(beforeShow, views)) return -1;
  if (valid(end, views)) return 0;
  if (beforeShow !== null && attributed && valid(end, views + 1)) return 1;
  return -1;
}
