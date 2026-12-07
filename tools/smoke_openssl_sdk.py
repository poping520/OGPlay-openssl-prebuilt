#!/usr/bin/env python3
"""只用 SDK 编译 C++20 离线冒烟程序并在目标平台运行。"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid
from build_openssl import ROOT, LOCAL, DEFAULT_ANDROID_SDK, link, run
from package_openssl_sdk import verify_shared, files

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--sdk', type=Path, default=ROOT / 'macos-arm64/release')
    p.add_argument('--android-sdk', type=Path, default=DEFAULT_ANDROID_SDK)
    p.add_argument('--serial')
    from windows_openssl import add_arguments, set_options
    add_arguments(p)
    p.add_argument('--platform', choices=['macos', 'android', 'windows', 'linux', 'ios'])
    p.add_argument('--cpu', choices=['arm64', 'x64'])
    p.add_argument('--compiler', choices=['msvc', 'clang-cl', 'both'], default='both')
    a = p.parse_args()
    set_options(a)
    root = a.sdk.resolve()
    m = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
    if (a.platform and a.platform != m['platform']) or (a.cpu and a.cpu != m['target_cpu']):
        p.error('平台参数与清单不符')
    if m['files'] != files(root):
        raise RuntimeError('SDK 文件与清单不符')
    verify_shared(root.parents[1] / 'licenses', 'licenses')
    verify_shared(root.parents[1] / m['shared_headers'] if m['shared_headers'] else root / 'include', 'headers')
    LOCAL.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=LOCAL, prefix='smoke-') as temp:
        exe = Path(temp) / 'smoke'
        if m['platform'] == 'windows':
            from windows_openssl import link_windows, execute, tools
            for compiler in (['msvc', 'clang-cl'] if a.compiler == 'both' else [a.compiler]):
                exe = Path(temp) / (compiler + '.exe')
                link_windows(root, m, ROOT / 'tools/smoke_openssl.cpp', exe, compiler=compiler)
                execute([exe, Path(temp) / 'observable.cnf'], env=tools().env)
                print(f'Windows {compiler} 全部离线冒烟通过', flush=True)
            return
        link(root, m, a.android_sdk, ROOT / 'tools/smoke_openssl.cpp', exe)
        if m['platform'] == 'ios':
            from build_openssl import check_ios_image
            check_ios_image(exe)
            saved = LOCAL / 'ios-link-smoke'
            saved.mkdir(exist_ok=True)
            import shutil
            shutil.copyfile(exe, saved / 'smoke_openssl')
            print('iOS smoke linked, not executed')
            return
        if m['platform'] in ('macos', 'linux'):
            if m['platform'] == 'macos' and m['target_cpu'] == 'x64':
                try:
                    run(['/usr/bin/arch', '-x86_64', '/usr/bin/true'], capture=True)
                except subprocess.CalledProcessError:
                    print('已链接；跳过运行：Rosetta 不可用')
                    return
            run([exe, Path(temp) / 'forbidden.cnf'])
        else:
            adb = [str(a.android_sdk.expanduser() / 'platform-tools/adb')]
            if a.serial:
                adb += ['-s', a.serial]
            devices = run(adb + ['devices'], capture=True)
            if not a.serial and len([s for s in devices.splitlines() if s.endswith('\tdevice')]) != 1:
                raise RuntimeError('需要恰好一台在线设备，或传入 --serial')
            model = run(adb + ['shell', 'getprop', 'ro.product.model'], capture=True).strip()
            api = run(adb + ['shell', 'getprop', 'ro.build.version.sdk'], capture=True).strip()
            abis = run(adb + ['shell', 'getprop', 'ro.product.cpu.abilist'], capture=True)
            if int(api) < m['minimum_android_api'] or 'arm64-v8a' not in abis:
                raise RuntimeError('设备 API 或 ABI 不满足 SDK 要求')
            print(f'Android 设备：{model}，API {api}', flush=True)
            remote = '/data/local/tmp/ogplay-openssl-' + uuid.uuid4().hex
            try:
                run(adb + ['shell', 'mkdir', '-m', '700', remote])
                run(adb + ['push', exe, remote + '/smoke'])
                run(adb + ['shell', 'chmod', '700', remote + '/smoke'])
                # API 25 的 adb shell 支持远端退出码传递。
                run(adb + ['shell', remote + '/smoke', remote + '/forbidden.cnf'])
            finally:
                run(adb + ['shell', 'rm', '-rf', remote])

if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, OSError, subprocess.CalledProcessError) as e:
        sys.exit(f'失败：{e}')
