"""Exercise actual application CSS, including Select's inner and outer boxes."""
import asyncio

import pytest
from textual.app import App
from textual.widgets import Button, Input, Select

from af3_tui.app import Af3TuiApp
from af3_tui.backend.models import EntitySpec, EntityType, JobSpec
from af3_tui.i18n import tr
from af3_tui.screens.field_options import JobChemistryScreen
from af3_tui.screens.history import HistoryScreen


class StyledApp(App):
    CSS = Af3TuiApp.CSS


@pytest.fixture(autouse=True)
def restore_event_loop_policy():
    original = asyncio.get_event_loop_policy()
    asyncio.set_event_loop_policy(asyncio.DefaultEventLoopPolicy())
    try:
        yield
    finally:
        asyncio.set_event_loop_policy(original)


@pytest.mark.parametrize('size', [(120, 45), (80, 24)])
def test_bond_row_controls_have_equal_height_and_select_opens(tmp_path, size):
    async def check():
        app = StyledApp()
        spec = JobSpec(jobs_root=str(tmp_path), entities=[
            EntitySpec(entity_type=EntityType.PROTEIN, sequence='ACDE'),
        ])
        async with app.run_test(size=size) as pilot:
            screen = JobChemistryScreen(spec)
            await app.push_screen(screen)
            await pilot.pause()
            assert str(screen.query_one('#chemistry_reset', Button).label) == tr('Reset')
            for side in ('a', 'b'):
                controls = [screen.query_one('#bond_' + side + '_' + suffix)
                            for suffix in ('chain', 'residue', 'atom')]
                assert {widget.region.height for widget in controls} == {3}
                assert len({widget.region.y for widget in controls}) == 1
                assert all(left.region.right <= right.region.x for left, right in zip(controls, controls[1:]))
                select = controls[0]
                select.scroll_visible(animate=False, immediate=True)
                select.focus()
                await pilot.pause()
                await pilot.press('enter')
                await pilot.pause()
                assert select.expanded
                await pilot.press('escape')
                await pilot.pause()
    asyncio.run(check())


def test_history_filters_align_with_application_css(tmp_path, monkeypatch):
    async def check():
        app = StyledApp()
        screen = HistoryScreen(JobSpec(jobs_root=str(tmp_path)))
        monkeypatch.setattr(screen, '_sync_donau_statuses', lambda: None)
        async with app.run_test(size=(120, 45)) as pilot:
            await app.push_screen(screen)
            await app.workers.wait_for_complete()
            await pilot.pause()
            controls = [screen.query_one('#history_search', Input),
                        screen.query_one('#history_status', Select), screen.query_one('#page_size', Select)]
            assert {widget.region.height for widget in controls} == {3}
            assert len({widget.region.y for widget in controls}) == 1
            info = screen.query_one('#information_scroll')
            assert not info.display
            for status in ('running', 'completed', 'failed'):
                screen._render_detail({'job_id': '1', 'status': status}, open_log=False)
                await pilot.pause()
                assert info.display == (status == 'completed')
                if not info.display:
                    log = screen.query_one('#detail').region.height
                    header = screen.query_one('#status_panel').region.height
                    assert abs(log - 0.8 * (header + log)) <= 1
    asyncio.run(check())
