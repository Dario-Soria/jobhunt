"""Desplegables tipo react-select: elegir la opción correcta o informar que falta (nunca fallar en silencio)."""
from playwright.sync_api import sync_playwright

from jobhunt.deliver import browser as br
from jobhunt.deliver.ats_forms import _fill_combobox
from jobhunt.forms import standard_key
from tests.test_tabs import chrome_cfg  # noqa: F401  (fixture)

SELECT = """<html><body>
<div class="select__control"><div id="v">Select...</div><input role="combobox" id="c"></div>
<div id="menu"></div>
<script>
const OPTS = ["A0: Beginner", "B1: Intermediate", "B2: Upper-Intermediate", "C1-C2: Advanced"];
const c = document.getElementById('c'), menu = document.getElementById('menu'), v = document.getElementById('v');
function render() {
  menu.innerHTML = '';
  OPTS.filter(o => o.toLowerCase().includes(c.value.toLowerCase())).forEach(o => {
    const d = document.createElement('div'); d.setAttribute('role', 'option'); d.textContent = o;
    d.onclick = () => { v.textContent = o; c.value = ''; menu.innerHTML = ''; };
    menu.appendChild(d);
  });
}
c.addEventListener('click', render); c.addEventListener('input', render);
c.addEventListener('keydown', e => { if (e.key === 'Escape') menu.innerHTML = ''; });
</script></body></html>"""


def test_combobox_picks_equivalent_option_or_reports(chrome_cfg):  # noqa: F811
    assert br.ensure_chrome(chrome_cfg)
    with sync_playwright() as pw:
        b = pw.chromium.connect_over_cdp(br.cdp_url(chrome_cfg))
        page = b.contexts[0].new_page()
        page.set_content(SELECT)
        loc = page.locator("#c")
        assert _fill_combobox(page, loc, "Fluent | Advanced | C1") == "C1-C2: Advanced"
        assert page.inner_text("#v") == "C1-C2: Advanced"
        page.set_content(SELECT)
        assert _fill_combobox(page, page.locator("#c"), "Company careers page") is None
        assert page.inner_text("#v") == "Select..."
        page.close()


def test_years_with_specific_technology_is_not_total_experience():
    assert standard_key("How many years of professional experience do you have?") == "years_experience"
    assert standard_key("Years of experience") == "years_experience"
    assert standard_key("How many years of experience do you have with Python and/or JavaScript?") is None
    assert standard_key("How many years of experience do you havewith LangChain, LlamaIndex, vector databases?") is None
