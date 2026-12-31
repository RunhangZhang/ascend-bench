"""V3 workbench regression checks, including the same launch gates as YAML."""
import html.parser
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import batch
import projects
from test_webapp import FREE, YAML
import webapp


class Structure(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
        self.assets = []
        self.navigation = []
        self.in_nav = False

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if 'id' in attr:
            self.ids.append(attr['id'])
        if tag == 'nav':
            self.in_nav = True
        if tag == 'button' and self.in_nav:
            self.navigation.append(attr['data-tab'])
        if tag in ('script', 'link'):
            self.assets.append(attr.get('src',attr.get('href')))

    def handle_endtag(self, tag):
        if tag == 'nav':
            self.in_nav = False


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()/'results'
        self.app = webapp.Platform(self.root, {'8','9'})

    def test_html_ids_navigation_and_served_files(self):
        dom = Structure()
        dom.feed((webapp.BASE/'web/index.html').read_text())
        self.assertEqual(dom.navigation, ['home','jobs','hardware'])
        self.assertEqual(len(dom.ids),len(set(dom.ids)))
        self.assertTrue({'hardwareLibrary','library','profile','projectArea','recentJob'} <= set(dom.ids))
        self.assertEqual(set(dom.assets),set(webapp.STATIC)-{'/'})
        for asset in dom.assets:
            self.assertTrue((webapp.BASE/'web'/webapp.STATIC[asset][0]).is_file())

    def test_one_quick_form_with_site_settings_in_hardware(self):
        html=(webapp.BASE/'web/index.html').read_text()
        dom=Structure()
        dom.feed(html)
        self.assertFalse({'dualTab','dualStart','dualConsent','dualModes'}.intersection(dom.ids))
        home=html.split('<section id="home">',1)[1].split('</section>',1)[0]
        for control in ('osTarget','placement','hcclScale','hcclModes','hcclOps','hcclFull',
                        'hcclFrom','hcclTo','hcclAllSizes','hcclPair','confirm','start'):
            self.assertIn('id="'+control+'"',home)
        self.assertNotIn('id="opBox"',home)
        self.assertEqual(home.count('data-ranks="32"'),1)
        self.assertNotIn('value="joint"',home)
        hardware=html.split('<section id="hardware"',1)[1].split('</section>',1)[0]
        for control in ('siteForm','nodeCards','dualDoctor','dualTable'):
            self.assertIn('id="'+control+'"',hardware)

    @patch('environment.issue',return_value='')
    def test_automatic_plans_dont_mutate_other_tabs(self, _issue):
        first = self.app.prepare(YAML)
        second = self.app.prepare(YAML.replace('[8]','[9]'))
        for _ in range(3):
            self.assertNotIn('ticket', self.app.plan(YAML))
        self.assertFalse(self.root.exists())
        with patch('runner.snapshot',return_value=FREE),patch('subprocess.Popen') as popen:
            popen.return_value.poll.return_value=0
            req = dict(ticket=first['ticket'],confirm=True)
            s = self.app.start(req)
            self.assertEqual(s['devices'], ['8'])
            self.assertTrue((self.root/s['id']/'exit.json').exists())
            self.assertEqual((self.root/s['id']/'suite.yaml').read_text(),YAML)
            with self.assertRaises(ValueError):
                self.app.start(req)
            self.assertIn(second['ticket'],self.app.previews)
            popen.assert_called_once()

    def test_expired_changed_or_busy_plan_cannot_run(self):
        with patch('subprocess.Popen') as popen:
            with patch('time.monotonic',return_value=0):
                ticket = self.app.prepare(YAML)['ticket']
            with patch('time.monotonic',return_value=301),self.assertRaisesRegex(ValueError,'过期'):
                self.app.start(dict(ticket=ticket,confirm=True))
            ticket = self.app.prepare(YAML)['ticket']
            self.app.allowed.clear()
            with self.assertRaisesRegex(ValueError,'变化'):
                self.app.start(dict(ticket=ticket,confirm=True))
            self.app.allowed.add('8')
            ticket = self.app.prepare(YAML)['ticket']
            with patch('runner.snapshot',return_value=''), self.assertRaisesRegex(ValueError,'未启动'):
                self.app.start(dict(ticket=ticket,confirm=True))
            popen.assert_not_called()
        self.assertFalse(self.root.exists())

    def test_multi_task_yaml_round_trip(self):
        text = self.app.templates['quick']
        edited = self.app.suite(dict(yaml=text,indices=[1,2],limits=[None,None]))
        self.assertNotIn('&id',edited['yaml'])
        rerun = self.app.suite(dict(yaml=edited['yaml'],selection=['8','9']))
        self.assertTrue(all(row['devices']=='8,9' for row in rerun['rows']))
        self.assertEqual(self.app.plan(rerun['yaml'])['tasks'],2)
        path = self.root.with_suffix('.yaml')
        path.write_text('tests: [&item {type: h2d}, *item]')
        with self.assertRaisesRegex(ValueError,'别名'):
            batch.load_config(path)

    def test_bounded_ticket_cache(self):
        first = self.app.prepare(YAML)
        last = [self.app.prepare(YAML) for _ in range(16)][-1]
        self.assertNotIn(first['ticket'],self.app.previews)
        self.assertIn(last['ticket'],self.app.previews)
        self.assertLessEqual(len(self.app.previews),16)

    def test_project_round_trip_for_every_preset_without_dispatch(self):
        with patch('runner.snapshot',side_effect=AssertionError),patch('subprocess.Popen',side_effect=AssertionError):
            for name, text in self.app.templates.items():
                with self.subTest(name=name):
                    projects.handle(self.app,dict(action='save',name=name,yaml=text))
                    scan=projects.handle(self.app,dict(action='coverage',name=name))
                    self.assertGreater(scan['missing'],0)
                    self.assertNotIn('ticket', scan['plan'])
                    plan=projects.handle(self.app,dict(action='prepare',name=name,signature=scan['signature']))['plan']
                    self.assertEqual(scan['plan']['commands'],plan['commands'])
                    self.assertEqual(scan['plan']['devices'],plan['devices'])
