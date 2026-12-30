// GitHub Pages may serve an older index after a release. A cached pre-Next page
// has no React bundle, and a cached Next page may reference a retired chunk.
(() => {
  async function recover() {
    const current = document.querySelector('meta[name="family-build"]')?.content;
    const url = new URL(location.href);
    const response = await fetch("version.json?check=" + Date.now(), { cache: "no-store" });
    if (!response.ok) return;
    const { build } = await response.json();
    if (!/^[a-f0-9]{12}$/.test(build) || build === current || url.searchParams.get("v") === build) return;
    url.searchParams.set("v", build);
    location.replace(url);
  }
  if (!document.querySelector('script[src*="/_next/"]')) {
    void recover().catch(() => {});
  } else {
    window.addEventListener(
      "error",
      (event) => {
        const el = event.target;
        if (el instanceof HTMLScriptElement && el.src.includes("/_next/")) void recover().catch(() => {});
      },
      true,
    );
  }
})();
