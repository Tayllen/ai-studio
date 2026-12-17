"""Match test files once, independently of the particular module's runner."""
from pathlib import Path
from core.v4.project_detector import ProjectDetector

PATTERNS = {
    'python': ('test*.py',),
    'go': ('*_test.go',),
    'php': ('*_test.php', 'test_*.php'),
    'rust': ('tests/*.rs', 'src/*.rs', 'src/**/*.rs'),
    'nodejs': tuple(f'*.{style}.{suffix}' for style in ('test', 'spec')
                    for suffix in ('mjs','cjs','js','ts','tsx','jsx')),
    'java_gradle': ('*Test.java','*Tests.java','*Test.kt','*Tests.kt'),
    'flutter': ('*_test.dart',),
}


def test_language(path):
    for language, patterns in PATTERNS.items():
        if any(path.match(pattern) for pattern in patterns):
            return language
    if path.suffix == '.rs' and 'src' in path.parts:
        return 'rust'
    return None


def runner_for(language):
    return {'static_web':'python', 'java_maven':'java_gradle'}.get(language, language)


class TestDetector:
    def detect(self, project_path, language):
        root = Path(project_path)
        if root.is_symlink() or not root.is_dir():
            return []
        return sorted(p.as_posix() for p in ProjectDetector(root).paths()
                      if test_language(p) == runner_for(language))
