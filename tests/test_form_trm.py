"""Formulario Ashby de TRM Labs (job 7996): lo que el agente no supo llenar ni aprender.

- Los desplegables de Ashby son un <input> con autocompletado: el valor elegido queda en el input, no en un
  contenedor "control" como en react-select. Antes se leían vacíos y no se aprendían.
- "Citizen (Argentina)" no da resultados en un buscador de países: hay que escribir "Argentina".
- Comisión, bono y equity son compensación: nunca se responden solos ni se aprenden.
"""
import pytest
from playwright.sync_api import sync_playwright

from jobhunt.deliver import browser as br
from jobhunt.deliver.ats_forms import _fill_combobox, _typed_variants, scan
from jobhunt.forms import sensitive_category, standard_key
from jobhunt.learned import VALUES_JS
from tests.test_tabs import chrome_cfg  # noqa: F401  (fixture)


@pytest.mark.parametrize("label,key", [
    ("Select your country of employment", "country"),
    ("What is your work location", "location"),
    ("Please list your most recent employer", "current_company"),
    ("How did you first learn about TRM or this role?", "how_did_you_hear"),
    ("What is your current notice period (if applicable)?", "availability"),
    ("Link to your Github profile", "github"),
    ("Where will you be based?", "location"),
])
def test_trm_standard_questions(label, key):
    assert standard_key(label) == key


@pytest.mark.parametrize("label", [
    "What is your expected annual sales commission at 100% of quota, in USD?",
    "What is your expected annual performance bonus, in USD?",
    "What is your expected total equity compensation for this role over four years, in USD?",
    "What are your OTE expectations?",
])
def test_compensation_is_sensitive(label):
    assert sensitive_category(label) == "salary"


def test_bonus_points_is_not_salary():
    assert sensitive_category("Bonus points: share a side project") is None


def test_typed_variants_try_parenthetical():
    assert _typed_variants("Citizen (Argentina)") == ["Citizen (Argentina)", "Argentina"]
    assert _typed_variants("Argentina") == ["Argentina"]


# Imita el autocompletado de Ashby: sin opciones hasta que se escribe; al elegir, el valor queda en el input.
ASHBY = """<html><body><form>
<fieldset class="_fieldEntry_x"><label for="c">Please select the country you hold citizenship in</label>
<div class="_inputContainer_x"><input id="c" role="combobox" class="_input_x ashby-application-form-input-autocomplete"></div>
</fieldset>
<div id="menu"></div>
<script>
const OPTS = ["Argentina", "Armenia", "Brazil", "Chile"];
const c = document.getElementById('c'), menu = document.getElementById('menu');
c.addEventListener('input', () => {
  menu.innerHTML = '';
  if (!c.value) return;
  OPTS.filter(o => o.toLowerCase().startsWith(c.value.toLowerCase())).forEach(o => {
    const d = document.createElement('div'); d.setAttribute('role', 'option'); d.textContent = o;
    d.onclick = () => { c.value = o; menu.innerHTML = ''; };
    menu.appendChild(d);
  });
});
c.addEventListener('keydown', e => { if (e.key === 'Escape') { menu.innerHTML = ''; } });
</script></form></body></html>"""


def test_ashby_autocomplete_fill_and_read(chrome_cfg):  # noqa: F811
    assert br.ensure_chrome(chrome_cfg)
    with sync_playwright() as pw:
        b = pw.chromium.connect_over_cdp(br.cdp_url(chrome_cfg))
        page = b.contexts[0].new_page()
        try:
            page.set_content(ASHBY)
            fields = scan(page)
            combo = next(f for f in fields if f.type == "combobox")
            loc = page.locator(f'[data-jh="{combo.idx[0]}"]')
            assert _fill_combobox(page, loc, "Citizen (Argentina)") == "Argentina"
            assert loc.input_value() == "Argentina"
            values = page.evaluate(VALUES_JS, [{"idx": f.idx, "type": f.type, "options": f.options} for f in fields])
            assert values[str(combo.idx[0])] == "Argentina"
        finally:
            page.close()
