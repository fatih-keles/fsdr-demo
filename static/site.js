const picker = document.querySelector(".picker");
if (picker) {
  const result = document.getElementById("selection");
  const submit = picker.querySelector("button[type=submit]");
  const initial = result.textContent;
  const update = () => {
    const slot = picker.querySelector("input[name=slot]:checked");
    result.textContent = slot ? result.dataset.date + " · " + slot.nextElementSibling.textContent : initial;
    result.classList.toggle("active", !!slot);
    submit.disabled = !slot;
  };
  update();
  window.addEventListener("pageshow", update);
  picker.addEventListener("change", update);

  // Keep the controls in view after server-rendered navigation on small screens.
  if (matchMedia("(max-width: 820px)").matches && location.search) {
    document.querySelector(".notice, .calendar").scrollIntoView();
  }
}
const toggle = document.querySelector(".password button");
if (toggle) {
  toggle.hidden = false;
  toggle.addEventListener("click", () => {
    const field = toggle.previousElementSibling;
    const show = field.type === "password";
    field.type = show ? "text" : "password";
    toggle.setAttribute("aria-label", show ? "Hide password" : "Show password");
  });
}
