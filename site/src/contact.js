(() => {
  const form = document.getElementById("contact-form");
  if (!form) return;
  const status = form.querySelector('[role="status"]');
  const sample = form.querySelector("#contact-example");
  const send = form.querySelector("#contact-save");
  let pending, busy = false;
  const lock = state => {
    busy = state;
    for (const field of form.elements) field.disabled = state;
  };
  form.addEventListener("input", () => {
    status.textContent = "";
    pending = null;
  });
  const reader = form.getAttribute("action") === "/api/reader/contact";
  sample?.addEventListener("click", () => {
    const fields = form.elements;
    if ((fields.name.value || fields.email.value || fields.message.value) &&
        !confirm("입력한 내용을 지우고 예시를 채울까요?")) return;
    form.reset();
    pending = null;
    fields.name.value = "예시 독자";
    fields.email.value = ["reader", "example.test"].join("@");
    fields.message.value = "기사에 표시된 통계 자료의 기준일을 확인해 주세요.";
    status.textContent = "예시를 채웠습니다. 안내문을 읽고 동의한 뒤 예시 접수를 눌러 주세요.";
    fields.consent.focus();
  });
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (busy || !form.reportValidity()) return;
    const fields = new FormData(form);
    const store = reader || event.submitter === send;
    const body = {name:fields.get("name"), email:fields.get("email"),
      message:fields.get("message"), consent:fields.has("consent")};
    if(store){
      const key = JSON.stringify(body);
      if(pending?.key !== key) pending = {key, request:crypto.randomUUID()};
      Object.assign(body,{form:3, policy:form.dataset.policy, request:pending.request, website:fields.get("website")});
    }
    lock(true);
    status.textContent = reader ? "문의를 접수하고 있습니다." : store ? "예시를 접수하고 있습니다." : "입력 내용을 확인하고 있습니다.";
    try {
      const response = await fetch(store ? "/api/reader/contact" : "/api/contact-test", {
        method:"POST", redirect:"error", mode:"same-origin",
        headers:{"Content-Type":"application/json",[store ? "X-Econ-Reader" : "X-Econ-Editor"]:"1"},
        body:JSON.stringify(body)
      });
      const result = await response.json();
      if (!response.ok) {
        status.textContent = result.error || "이름, 이메일, 문의 내용과 동의 항목을 확인해 주세요.";
      } else if (reader && result.accepted && result.rehearsal === false) {
        pending = null;
        form.reset();
        status.textContent = "문의를 접수했습니다.";
      } else if (store && result.accepted && result.rehearsal === true && result.sent === false) {
        pending = null;
        form.reset();
        status.textContent = reader
          ? "모의 접수를 마쳤습니다. 실제 문의로 전달되거나 메일이 발송되지 않았습니다."
          : "개발 문의함에 예시를 접수했습니다. 외부로 메일을 보내지 않았습니다.";
      } else if (!store && result.valid && !result.saved && !result.sent) {
        status.textContent = "입력 확인을 마쳤습니다. 문의를 저장하거나 메일을 보내지 않았습니다.";
      } else throw Error("Unexpected response");
    } catch {
      status.textContent = "응답을 확인하지 못했습니다. 입력을 유지했으니 같은 버튼을 다시 눌러 주세요.";
    } finally {
      lock(false);
    }
  });
  lock(false);
})();
