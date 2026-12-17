// belfry.<domain>/tests while a run goes on: asks the belfry now and then and shows the page
// again when a test ended. No library, no request to anywhere but this belfry.
(function () {
  var el = document.querySelector('[data-tests-run]');
  if (!el) return;
  var key = el.getAttribute('data-tests-run');
  function tick() {
    fetch('/tests/state.json', { credentials: 'same-origin', cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (d && d.key !== key) { location.reload(); return; }
        setTimeout(tick, 2500);
      })
      .catch(function () { setTimeout(tick, 5000); });
  }
  setTimeout(tick, 2000);
})();
