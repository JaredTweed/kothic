import unittest
import sys
from pathlib import Path
from copy import deepcopy

# Add `src` directory to the import paths
sys.path.insert(0, str(Path(__file__).parent.parent / 'src'))

import drules
import libkomwm
from libkomwm import komap_mapswithme


class LibKomwmTest(unittest.TestCase):
    def test_get_type_tags(self):
        def items(selectors):
            # The order matters: the first tag is the type's main one.
            return list(libkomwm.get_type_tags(selectors).items())

        self.assertEqual(items('[highway=primary][bridge?]'), [('highway', 'primary'), ('bridge', 'yes')])
        # Only the first selector counts.
        self.assertEqual(items('[amenity=parking][fee],[amenity=parking][parking=lane]'),
                         [('amenity', 'parking'), ('fee', 'yes')])
        # A forbidden key is absent, so that MapCSS [!tunnel] matches the type.
        self.assertEqual(items('[natural=water][intermittent=yes][!tunnel]'),
                         [('natural', 'water'), ('intermittent', 'yes')])

    def test_generate_drules_mini(self):
        assets_dir = Path(__file__).parent / 'assets' / 'case-2-generate-drules-mini'

        class Options(object):
            pass

        options = Options()
        options.data = None
        options.minzoom = 0
        options.maxzoom = 10
        options.txt = True
        options.filename = str( assets_dir / "main.mapcss" )
        options.outfile = str( assets_dir / "style_output" )
        options.priorities_path = str( assets_dir / "include" )

        try:
            # Save state
            libkomwm.MULTIPROCESSING = False
            prio_ranges_orig = deepcopy(libkomwm.prio_ranges)
            libkomwm.visibilities = {}

            # Run style generation
            komap_mapswithme(options)

            # Restore state
            libkomwm.prio_ranges = prio_ranges_orig
            libkomwm.MULTIPROCESSING = True
            libkomwm.visibilities = {}

            # Check that types.txt contains 1173 lines
            with open(assets_dir / "types.txt", "rt") as typesFile:
                lines = [line.strip() for line in typesFile]
                self.assertEqual(len(lines), 1173, "Generated types.txt file should contain 1173 lines")
                self.assertEqual(len([line for line in lines if line!="mapswithme"]), 148, "Actual types count should be 148 as in mapcss-mapping.csv")

            # Check that style_output.bin has 20 types with drawing rules.
            container = drules.load_container(assets_dir / "style_output.bin")
            self.assertEqual(len(container.cont), 20,
                             "Generated style_output.bin should contain 20 types with drawing rules")

            def lines_at(type_name, zoom):
                classif = next(c for c in container.cont if c.name == type_name)
                return next(e for e in classif.element if e.scale == zoom).lines

            def element_at(type_name, zoom):
                classif = next(c for c in container.cont if c.name == type_name)
                return next(e for e in classif.element if e.scale == zoom)

            # A zero font size suppresses an inherited shield instead of emitting a zero-height
            # element for the renderer to discard.
            self.assertFalse(element_at("highway-motorway", 10).shield._is_set())
            self.assertEqual(element_at("highway-trunk", 10).shield.height, 9)

            # An automatic casing is rendered below its line (priority - 1), keeps its own
            # linecap and is 2 * casing-width wider than the line. Both casing rules in
            # include/Roads.mapcss use a width of 1.
            casing, line = lines_at("highway-world_level", 4)
            self.assertEqual((line.cap, line.priority), (drules.BUTTCAP, 310))
            self.assertEqual((casing.cap, casing.priority), (drules.ROUNDCAP, 309))
            self.assertAlmostEqual(casing.width, line.width + 2, places=5)

            # 'casing-width-add' widens the line first, so the casing is 2 * (width + add).
            # It must be resolved even when the line carries its own width.
            casing, line = lines_at("highway-world_towns_level", 6)
            self.assertEqual(casing.priority, line.priority - 1)
            self.assertAlmostEqual(casing.width, (line.width + 1) * 2, places=5)

        finally:
            # Clean up generated files
            files2delete = ["classificator.txt", "colors.txt", "patterns.txt", "style_output.bin",
                            "style_output.txt", "types.txt", "visibility.txt"]
            for filename in files2delete:
                (assets_dir / filename).unlink(missing_ok=True)

    def compile_classifier_style(self, css, error=None):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / 'style.mapcss').write_text(css, encoding='utf-8')
            (directory / 'mapcss-dynamic.txt').write_text('name\nextra_tag\n', encoding='utf-8')
            (directory / 'mapcss-mapping.csv').write_text(
                'highway|tertiary;1;\nhwtag|oneway;2;\nhwtag|lit;3;\nhighway|path|bicycle;4;\n', encoding='utf-8')
            for number, group in enumerate(('BG-by-size', 'BG-top', 'FG', 'overlays'), 1):
                (directory / f'priorities_{number}_{group}.prio.txt').write_text(
                    'highway-tertiary\nhighway-tertiary::outer\nhighway-tertiary::stripe\n=== 100\n'
                    if group == 'FG' else '', encoding='utf-8')

            output = directory / 'rules'
            run = subprocess.run([sys.executable, libkomwm.__file__, '-s', str(directory / 'style.mapcss'),
                                  '-o', str(output), '-d', tmp, '-p', tmp, '-t', '15'], capture_output=True, text=True)
            if error is not None:
                self.assertNotEqual(run.returncode, 0, run.stdout + run.stderr)
                self.assertIn(error, run.stderr)
                self.assertFalse(output.with_suffix('.bin').exists())
                return
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            rules = drules.load_container(output.with_suffix('.bin'))
            road = next(entry for entry in rules.cont if entry.name == 'highway-tertiary')
            return [element for element in road.element if element.scale == 15]

    def matching_lines(self, elements, *types, named=False):
        def matches(guard):
            if guard in ('name', '!name'):
                return named == (guard == 'name')
            operator, path = guard.split('=', 1)
            self.assertIn(operator, ('extra_tag', 'extra_tag!'))
            present = any(kind == path or kind.startswith(path + '=') for kind in types)
            return present == (operator == 'extra_tag')

        return [line for element in elements if all(matches(guard) for guard in element.apply_if)
                for line in element.lines]

    def test_classifier_override_keeps_base_rule(self):
        rules = self.compile_classifier_style('''
line|z15[highway=tertiary] { width: 1; color: #000000; }
line|z15[highway=tertiary][ hwtag = oneway ] { width: 3; }
''')
        self.assertEqual([line.width for line in self.matching_lines(rules)], [1])
        self.assertEqual([line.width for line in self.matching_lines(rules, 'hwtag=oneway')], [3])

    def test_classifier_group_applies_when_either_alternative_matches(self):
        rules = self.compile_classifier_style('''
line|z15[highway=tertiary] { width: 1; color: #000000; }
line|z15[highway=tertiary][hwtag=oneway],
line|z15[highway=tertiary][extra_tag!=highway = path] { width: 2; }
''')
        self.assertEqual([line.width for line in self.matching_lines(rules, 'highway=path=bicycle')], [1])
        for types in [(), ('hwtag=oneway',), ('hwtag=oneway', 'highway=path=bicycle')]:
            with self.subTest(types=types):
                self.assertEqual([line.width for line in self.matching_lines(rules, *types)], [2])

    def test_classifier_overrides_cascade_when_both_match(self):
        rules = self.compile_classifier_style('''
line|z15[highway=tertiary] { width: 1; color: #000000; }
line|z15[highway=tertiary][hwtag=oneway] { width: 3; }
line|z15[highway=tertiary][hwtag=lit] { dashes: 2,4; }
''')
        [line] = self.matching_lines(rules, 'hwtag=oneway', 'hwtag=lit')
        self.assertEqual(line.width, 3)
        self.assertEqual(line.dashdot.dd, [2, 4])

    def test_classifier_group_preserves_layer_order_for_eval(self):
        rules = self.compile_classifier_style('''
line|z15[highway=tertiary] { width: 1; color: #000000; }
line|z15[highway=tertiary][hwtag=oneway]::stripe,
line|z15[highway=tertiary]::outer,
line|z15[highway=tertiary]::stripe { width: eval(prop("width") + 1); color: eval(prop("color")); }
''')
        self.assertEqual([line.width for line in self.matching_lines(rules)], [1, 2, 3])
        self.assertEqual([line.width for line in self.matching_lines(rules, 'hwtag=oneway')], [1, 3, 2])

    def test_classifier_branch_with_name_guards(self):
        rules = self.compile_classifier_style('''
line|z15[highway=tertiary] { width: 1; color: #000000; }
line|z15[highway=tertiary][hwtag=oneway][name] { width: 3; }
line|z15[highway=tertiary][hwtag=oneway][!name] { width: 2; }
''')
        for named, width in [(False, 2), (True, 3)]:
            with self.subTest(named=named):
                self.assertEqual([line.width for line in self.matching_lines(rules, named=named)], [1])
                self.assertEqual([line.width for line in self.matching_lines(rules, 'hwtag=oneway', named=named)], [width])

    def test_invalid_classifier_paths_fail_compilation(self):
        for condition, error in [('extra_tag=hwtag==oneway', 'Empty classifier path component'),
                                 ('extra_tag=hwtag=missing', 'Unknown extra_tag classifier paths hwtag=missing'),
                                 ('extra_tag>hwtag=oneway', 'Unsupported classifier condition')]:
            with self.subTest(condition=condition):
                self.compile_classifier_style(
                    f'line|z15[highway=tertiary][{condition}] {{ width: 2; color: #000000; }}', error=error)

    def test_generate_drules_validation_errors(self):
        assets_dir = Path(__file__).parent / 'assets' / 'case-3-styles-validation'  # noqa: F841
        # TODO: needs refactoring of libkomwm.validation_errors_count to have a list
        #       of validation errors.
        self.assertTrue(True)
