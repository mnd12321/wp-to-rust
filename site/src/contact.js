(() => {
  const form = document.getElementById("contact-form");
  if (!form) return;
  const button = form.querySelector("button");
  const status = form.querySelector('[role="status"]');
  button.disabled = false;
  form.addEventListener("input", () => { status.textContent = ""; });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (button.disabled || !form.reportValidity()) return;
    const fields = new FormData(form);
    button.disabled = true;
    status.textContent = "확인 중입니다.";
    try {
      const response = await fetch("/api/contact-test", {
        method: "POST", redirect: "error", mode: "same-origin",
        headers: {"Content-Type": "application/json", "X-Econ-Editor": "1"},
        body: JSON.stringify({
          name: fields.get("name"), email: fields.get("email"),
          message: fields.get("message"), consent: fields.has("consent"),
        }),
      });
      const result = await response.json();
      status.textContent = response.ok && result.valid && !result.saved && !result.sent
        ? "입력 확인을 마쳤습니다. 개발 사이트에서 접수하거나 메일을 보내지 않았습니다."
        : "이름, 이메일, 문의 내용과 동의 항목을 확인해 주세요.";
    } catch {
      status.textContent = "입력 내용을 유지했습니다. 연결을 확인한 뒤 다시 시도해 주세요.";
    } finally {
      button.disabled = false;
    }
  });
})();
