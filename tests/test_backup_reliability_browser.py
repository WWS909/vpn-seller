"""Owner can check a stored backup without restoring it; fake shop only."""
import os
import pytest
from test_delivery_browser import mobile  # noqa:F401

pytestmark = pytest.mark.skipif(not os.getenv('CHROME_PATH'), reason='set CHROME_PATH for mobile browser')


def test_backup_verification_in_owner_panel(client, admin, mobile):
    from playwright.sync_api import expect
    created = client.post('/api/admin/backups', headers=admin)
    assert created.is_success
    mobile.goto('http://shop.test/admin#settings')
    mobile.locator('#loginPass').fill('correct-horse-battery')
    mobile.locator('.lcard button').click()
    row = mobile.locator('#bkList .keybox').first
    expect(row).to_be_visible()
    expect(mobile.locator('#bkList')).to_contain_text('1 / 1')
    mobile.set_viewport_size({'width':320,'height':760})
    assert row.evaluate('e => e.scrollWidth <= e.clientWidth+1')
    mobile.locator('#bkList button[aria-label="Проверить архив"]').first.click()
    expect(mobile.locator('#toast')).to_contain_text('таблицы и список файлов сверены')
    if os.getenv('BACKUP_PANEL_SCREENSHOT'):
        mobile.locator('#bkList').scroll_into_view_if_needed()
        mobile.screenshot(path=os.environ['BACKUP_PANEL_SCREENSHOT'], animations='disabled')


def test_missing_archive_warning_only_when_daily_backups_enabled(client, admin, mobile):
    from playwright.sync_api import expect
    mobile.goto('http://shop.test/admin#settings')
    mobile.locator('#loginPass').fill('correct-horse-battery')
    mobile.locator('.lcard button').click()
    warning=mobile.locator('#bkList').get_by_text('Автокопирование включено, но свежего архива нет.', exact=False)
    expect(warning).to_be_visible()
    assert client.post('/api/admin/settings',headers=admin,json={'backup_enabled':'0'}).is_success
    mobile.evaluate('loadBackups()')
    expect(warning).to_have_count(0)
