/* Each person comes in when scrolled to, once. Without this file, or with reduced motion, everyone is simply there. */
const people = document.getElementById("people");
if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {
  people.classList.add("wait");
  const seen = new IntersectionObserver((found) => found.forEach((one) => {
    if (one.isIntersecting) { one.target.classList.add("here"); seen.unobserve(one.target); }
  }), { rootMargin: "0px 0px -12% 0px" });
  for (const person of people.children) seen.observe(person);
}
