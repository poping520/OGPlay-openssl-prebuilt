#!/usr/bin/env python3
"""暂存、打包和复验 OpenSSL SDK；所有目标目录必须不存在。"""
from __future__ import annotations
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from build_openssl import (ROOT, LOCAL, VERSION, SHA256, LIBS, TARGETS, DEFAULT_ANDROID_SDK,
                           record, write_json, verify_archives, whole_link, fields, compiler, run)

DEFAULT_DESTINATION = LOCAL / 'openssl-sdk'

def files(root):
    result = []
    for p in sorted(root.rglob('*')):
        if p.is_symlink():
            raise RuntimeError(f'不允许符号链接：{p}')
        if p.is_file() and p != root / 'manifest.json':
            result.append(record(p, root))
    return result

@contextmanager
def staging(dest):
    if dest.exists() or dest.is_symlink():
        raise RuntimeError(f'目标目录已存在：{dest}')
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix='.staging-') as temp:
        root = Path(temp)
        yield root
        if dest.exists():
            raise RuntimeError(f'目标目录已存在：{dest}')
        root.chmod(0o755)
        root.rename(dest)

def shared_manifest(root, kind):
    write_json(root / 'manifest.json', dict(schema_version=1, kind=kind, openssl_version=VERSION,
                                         source_sha256=SHA256, files=files(root)))

def verify_shared(root, kind):
    m = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
    expected = dict(schema_version=1, kind=kind, openssl_version=VERSION, source_sha256=SHA256)
    if any(m.get(k) != v for k, v in expected.items()) or m.get('files') != files(root) or not m['files']:
        raise RuntimeError(f'{kind} 清单不匹配：{root}')
    names = {r['path'] for r in m['files']}
    if kind == 'licenses' and names != {'LICENSE.txt'}:
        raise RuntimeError('许可证文件集合错误')
    if kind == 'headers' and (not {'openssl/ssl.h', 'openssl/configuration.h', 'openssl/opensslconf.h'} <= names or any(not n.startswith('openssl/') or not n.endswith('.h') for n in names)):
        raise RuntimeError('公共头文件集合错误')

def header_records(build):
    root = build / 'sdk/include'
    records = files(root)
    if not records:
        raise RuntimeError(f'缺少已构建的公共头文件：{root}')
    return records

def unified_configuration(data, platform):
    text = data.decode('utf-8')
    mac = '# ifndef OPENSSL_SYS_MACOSX\n#  define OPENSSL_SYS_MACOSX 1\n# endif\n'
    expected = 1 if platform == 'macos' else 0
    rc4 = '# define RC4_INT unsigned ' + ('int' if platform == 'macos' else 'char') + '\n'
    if text.count(mac) != expected or text.count(rc4) != 1:
        raise RuntimeError('configuration.h 的已知平台差异发生变化，需审查后更新合并规则')
    text = text.replace(mac, '')
    platform_guard = (
        '/* OGPlay 打包生成：仅按编译目标选择平台差异，其余配置与上游一致。 */\n'
        '#if !((defined(__APPLE__) && defined(__MACH__) && (defined(__aarch64__) || defined(__x86_64__))) \\\n'
        '      || (defined(__ANDROID__) && defined(__aarch64__)))\n'
        '# error "OGPlay OpenSSL SDK：尚未支持此编译目标"\n'
        '#endif\n'
        '#if defined(__APPLE__) && defined(__MACH__)\n' + mac + '#endif\n')
    marker = '# define OPENSSL_CONFIGURED_API 30500\n'
    if text.count(marker) != 1:
        raise RuntimeError('configuration.h 版本标记变化')
    text = text.replace(marker, platform_guard + marker)
    text = text.replace(rc4, '#if defined(__ANDROID__)\n# define RC4_INT unsigned char\n#else\n# define RC4_INT unsigned int\n#endif\n')
    return text.encode('utf-8')

def shared_header_bytes(build):
    m = json.loads((build / 'build-config.json').read_text(encoding='utf-8'))
    result = {}
    for r in header_records(build):
        name = r['path']
        data = (build / 'sdk/include' / name).read_bytes()
        result[name] = unified_configuration(data, m['platform']) if name == 'openssl/configuration.h' else data
    return result

def verify_header_configuration(build, headers, sdk):
    m = json.loads((build / 'build-config.json').read_text(encoding='utf-8'))
    def macros(include):
        args = compiler(m['platform'], m['target_cpu'], sdk)
        return set(run(args + ['-std=c++20', '-dM', '-E', '-x', 'c++', '-I', include,
                               '-include', 'openssl/configuration.h', '/dev/null'], capture=True).splitlines())
    if macros(build / 'sdk/include') != macros(headers):
        raise RuntimeError('共用 configuration.h 预处理结果与目标原始配置不同')
    return dict(status='通过', method='目标编译器 -dM：与原始生成配置的全部宏逐项相等')

def package_headers(builds, dest, sdk):
    variants = [shared_header_bytes(b) for b in builds]
    if any(v != variants[0] for v in variants[1:]):
        raise RuntimeError('头文件还有已知两处之外的平台差异，拒绝生成共用 include')
    with staging(dest) as root:
        for name, data in variants[0].items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        for build in builds:
            verify_header_configuration(build, root, sdk)
        shared_manifest(root, 'headers')
        verify_shared(root, 'headers')
    print('共用头文件打包及目标配置等价验证通过：', dest)

def package_licenses(source, dest):
    with staging(dest) as root:
        shutil.copyfile(source / 'LICENSE.txt', root / 'LICENSE.txt')
        shared_manifest(root, 'licenses')
        verify_shared(root, 'licenses')
    print('许可证打包通过：', dest)

def package(build, dest, sdk):
    m = json.loads((build / 'ogplay-openssl-manifest.json').read_text(encoding='utf-8'))
    target = dest / f'{m["platform"]}-{m["target_cpu"]}/release'
    verify_shared(dest / 'licenses', 'licenses')
    headers = dest / 'include'
    if m['platform'] == 'windows':
        from windows_openssl import verify_windows_headers
        verify_shared(headers, 'headers')
        m['header_configuration'] = verify_windows_headers(build, build / 'sdk/include', headers)
        m['shared_headers'] = ''
    elif headers.exists():
        verify_shared(headers, 'headers')
        actual = {r['path']: (headers / r['path']).read_bytes() for r in files(headers)}
        if shared_header_bytes(build) != actual:
            raise RuntimeError('构建头文件与共用头文件不同')
        m['header_configuration'] = verify_header_configuration(build, headers, sdk)
        m['shared_headers'] = 'include'
    else:
        m['shared_headers'] = ''
    with staging(target) as root:
        for name in m['link_order']:
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(build / 'sdk' / name, root / name)
        if not m['shared_headers']:
            shutil.copytree(build / 'sdk/include', root / 'include')
            shared_manifest(root / 'include', 'headers')
        m['files'] = files(root)
        m['verification'] = verify_archives(root, m['platform'], m['target_cpu'], sdk, dest / 'include' if m['shared_headers'] else root / 'include')
        m['whole_archive_link'] = whole_link(root, m, sdk)
        write_json(root / 'manifest.json', m)
    verify(target, sdk)
    print('平台打包通过：', target)

def verify(root, sdk):
    m = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
    expected = fields(m['platform'], m['target_cpu'], sdk)
    for k, value in expected.items():
        if k not in ({'shared_headers', 'system_libraries'} if m['platform'] == 'windows' else {'shared_headers'}) and m.get(k) != value:
            raise RuntimeError(f'平台清单字段错误：{k}')
    if m.get('shared_headers') not in ('', 'include') or m.get('files') != files(root):
        raise RuntimeError('平台文件或布局不匹配')
    parent = root.parents[1]
    verify_shared(parent / 'licenses', 'licenses')
    headers = parent / 'include' if m['shared_headers'] else root / 'include'
    verify_shared(headers, 'headers')
    expected_names = set(m['link_order'])
    if not m['shared_headers']:
        expected_names |= {'include/manifest.json'} | {'include/' + r['path'] for r in files(headers)}
    if {r['path'] for r in m['files']} != expected_names:
        raise RuntimeError('平台包含非 SDK 文件')
    if m['platform'] == 'windows':
        from windows_openssl import compare_headers, discover_libraries
        if m['shared_headers'] or compare_headers(headers, parent / 'include', m['header_configuration']['generated_headers']) != m['header_configuration']['shared_header_differences']:
            raise RuntimeError('Windows 头文件差异与清单不符')
        libraries, evidence = discover_libraries(root, expected)
        if libraries != m['system_libraries'] or evidence != m['system_library_probe']:
            raise RuntimeError('Windows 系统库实测结果与清单不符')
    result = verify_archives(root, m['platform'], m['target_cpu'], sdk, headers)
    if result != m['verification'] or whole_link(root, m, sdk) != m['whole_archive_link']:
        raise RuntimeError('验证结果与清单不符')
    print('SDK 复验通过：', root)

def self_test():
    base = '# define OPENSSL_CONFIGURED_API 30500\n# define RC4_INT unsigned char\n'
    mac = '# ifndef OPENSSL_SYS_MACOSX\n#  define OPENSSL_SYS_MACOSX 1\n# endif\n' + base.replace('unsigned char', 'unsigned int')
    assert unified_configuration(base.encode(), 'android') == unified_configuration(mac.encode(), 'macos')
    try:
        unified_configuration(base.replace('unsigned char', 'unsigned long').encode(), 'android')
    except RuntimeError:
        pass
    else:
        raise AssertionError('未拒绝未知的平台配置差异')
    with tempfile.TemporaryDirectory() as temp:
        p = Path(temp) / 'licenses'
        with staging(p) as root:
            (root / 'LICENSE.txt').write_text('许可证测试', encoding='utf-8')
            shared_manifest(root, 'licenses')
        verify_shared(p, 'licenses')
        try:
            with staging(p):
                pass
        except RuntimeError:
            pass
        else:
            raise AssertionError('未拒绝已存在目录')
        (p / 'LICENSE.txt').write_text('篡改', encoding='utf-8')
        try:
            verify_shared(p, 'licenses')
        except RuntimeError:
            pass
        else:
            raise AssertionError('未检测到篡改')
    windows_header_self_test()
    print('打包工具自测通过')

def windows_header_self_test():
    from windows_openssl import compare_headers
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        own, shared = root / 'own', root / 'shared'
        own.mkdir(); shared.mkdir()
        for directory in (own, shared):
            (directory / 'ssl.h').write_bytes(b'public')
            (directory / 'configuration.h').write_bytes(b'original')
        (own / 'configuration.h').write_bytes(b'windows')
        assert len(compare_headers(own, shared, ['configuration.h'])) == 1
        (own / 'ssl.h').write_bytes(b'changed')
        try:
            compare_headers(own, shared, ['configuration.h'])
        except RuntimeError:
            pass
        else:
            raise AssertionError('未拒绝非生成头文件差异')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('command', nargs='?', choices=['package-headers', 'package-licenses', 'package', 'verify', 'verify-headers', 'verify-licenses'])
    p.add_argument('--self-test', action='store_true')
    p.add_argument('--source', type=Path, default=ROOT / 'openssl')
    p.add_argument('--build', type=Path, action='append')
    p.add_argument('--destination', type=Path, default=DEFAULT_DESTINATION)
    p.add_argument('--headers', type=Path)
    p.add_argument('--licenses', type=Path)
    p.add_argument('--sdk', type=Path, default=ROOT / 'macos-arm64/release')
    p.add_argument('--android-sdk', type=Path, default=DEFAULT_ANDROID_SDK)
    from windows_openssl import add_arguments, set_options
    add_arguments(p)
    p.add_argument('--platform', choices=['macos', 'android', 'windows'])
    p.add_argument('--cpu', choices=['arm64', 'x64'])
    a = p.parse_args()
    set_options(a)
    if a.self_test:
        self_test(); return
    headers = a.headers or (a.destination / 'include' if a.command == 'package-headers' else ROOT / 'include')
    licenses = a.licenses or (a.destination / 'licenses' if a.command == 'package-licenses' else ROOT / 'licenses')
    builds = [x.resolve() for x in a.build] if a.build else [LOCAL / f'{p}-{c}' for p, c in TARGETS if p != 'windows']
    if a.platform and a.cpu and (a.platform, a.cpu) not in TARGETS:
        p.error('不支持的平台与 CPU 组合')
    if a.command in ('package', 'verify') and a.platform:
        path = builds[0] / 'ogplay-openssl-manifest.json' if a.command == 'package' else a.sdk / 'manifest.json'
        selected = json.loads(path.read_text(encoding='utf-8'))
        if selected['platform'] != a.platform or (a.cpu and selected['target_cpu'] != a.cpu):
            p.error('平台参数与清单不符')
    if a.command == 'package-headers':
        package_headers(builds, headers.resolve(), a.android_sdk)
    elif a.command == 'package-licenses':
        package_licenses(a.source.resolve(), licenses.resolve())
    elif a.command == 'package':
        if not a.build or len(a.build) != 1:
            p.error('package 需要一个 --build')
        package(builds[0], a.destination.resolve(), a.android_sdk)
    elif a.command == 'verify':
        verify(a.sdk.resolve(), a.android_sdk)
    elif a.command in ('verify-headers', 'verify-licenses'):
        verify_shared((headers if a.command == 'verify-headers' else licenses).resolve(), 'headers' if a.command == 'verify-headers' else 'licenses')
        print('共享目录验证通过')
    else:
        p.error('需要子命令')

if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, OSError, subprocess.CalledProcessError) as e:
        sys.exit(f'失败：{e}')
