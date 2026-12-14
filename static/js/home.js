// Home page: the recommendation list re-loads when the sort dropdown changes.
(function () {
    const select = document.getElementById('sort-select');
    const list = document.getElementById('top-list');
    if (!select || !list) return;

    select.addEventListener('change', async () => {
        list.classList.add('list-loading');
        try {
            const res = await fetch(`/fragment/top-hospitals?sort=${encodeURIComponent(select.value)}`);
            if (!res.ok) throw new Error('bad response');
            list.innerHTML = await res.text();   // HTML rendered (and escaped) by the server
            list.scrollTop = 0;
        } catch (err) {
            console.error('Could not reload the list:', err);   // keep the old list
        } finally {
            list.classList.remove('list-loading');
        }
    });
})();
