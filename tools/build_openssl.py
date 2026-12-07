#!/usr/bin/env python3
"""构建并验证 OGPlay 使用的可重定位 OpenSSL 静态库。"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / '.local'
VERSION = '3.5.9'
SHA256 = '603f5602e2eef00d77fbd429d34dcd5822bb301757a1bc9cdb24c670f1eb859a'
URL = f'https://github.com/openssl/openssl/releases/download/openssl-{VERSION}/openssl-{VERSION}.tar.gz'
NDK_VERSION = '30.0.16248370'
DEFAULT_ANDROID_SDK = Path.home() / 'Library/Android/sdk'
OPTIONS = ['no-shared', 'no-module', 'no-dso', 'no-engine', 'no-autoload-config',
           'no-quic', 'no-docs', 'no-ssl3']
LIBS = ['lib/libssl.a', 'lib/libcrypto.a']
TARGETS = {('macos', 'arm64'): 'darwin64-arm64-cc', ('macos', 'x64'): 'darwin64-x86_64-cc',
           ('android', 'arm64'): 'android-arm64', ('windows', 'x64'): 'VC-WIN64A',
           ('linux', 'x64'): 'linux-x86_64', ('ios', 'arm64'): 'ios64-xcrun'}
KEYS = ['TLS_client_method', 'TLS_server_method', 'SSL_CTX_new', 'SSL_new', 'SSL_ctrl',
        'BIO_new_bio_pair', 'BIO_s_mem', 'SSL_get0_peer_certificate', 'SSL_get1_session',
        'X509_STORE_CTX_new', 'EVP_PKEY_Q_keygen']

def run(args, cwd=None, env=None, capture=False):
    p = subprocess.run([str(x) for x in args], cwd=cwd, env=env, check=True,
                       stdout=subprocess.PIPE if capture else None, stderr=subprocess.PIPE if capture else None)
    return p.stdout.decode('utf-8', errors='replace') if capture else None

def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def record(p, root):
    return dict(path=p.relative_to(root).as_posix(), size=p.stat().st_size, sha256=digest(p))

def write_json(p, obj):
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')

def ndk(sdk):
    p = Path(sdk).expanduser().resolve() / 'ndk' / NDK_VERSION
    if not (p / 'source.properties').is_file() or f'Pkg.Revision = {NDK_VERSION}' not in (p / 'source.properties').read_text():
        raise RuntimeError('需要指定的 NDK r30')
    return p / 'toolchains/llvm/prebuilt/darwin-x86_64'

def config(platform, cpu, sdk=DEFAULT_ANDROID_SDK):
    if (platform, cpu) not in TARGETS:
        raise RuntimeError(f'暂不支持 {platform}-{cpu}')
    if platform == 'windows':
        from windows_openssl import configure_args
        return configure_args()
    args = [TARGETS[platform, cpu], *OPTIONS, '--prefix=/ogplay-openssl', '--openssldir=/ogplay-openssl/ssl',
            '-O3', '-fvisibility=hidden', '-g0', '-fPIC']
    if platform == 'macos':
        args += [f'--target={"x86_64" if cpu == "x64" else cpu}-apple-macos13.3']
    elif platform == 'ios':
        args += ['--target=arm64-apple-ios14.0', '-mios-version-min=14.0']
    elif platform == 'android':
        args += ['-D__ANDROID_API__=23']
    return args

def compiler(platform, cpu, sdk):
    if platform == 'ios':
        return [run(['xcrun', '--sdk', 'iphoneos', '-f', 'clang++'], capture=True).strip(),
                '--target=arm64-apple-ios14.0', '-isysroot',
                run(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], capture=True).strip()]
    if platform == 'linux':
        return ['clang++']
    if platform == 'macos':
        return ['/usr/bin/clang++', f'--target={"x86_64" if cpu == "x64" else cpu}-apple-macos13.3']
    return [str(ndk(sdk) / 'bin/aarch64-linux-android23-clang++'), '-static-libstdc++']

def environment(platform, sdk):
    if platform == 'windows':
        from windows_openssl import tools
        return tools().env
    env = os.environ.copy()
    # 不允许宿主环境静默改变构建参数。
    for k in ['CFLAGS', 'CPPFLAGS', 'CXXFLAGS', 'LDFLAGS', 'CC', 'CXX', 'AR', 'RANLIB', 'CROSS_COMPILE', 'MACOSX_DEPLOYMENT_TARGET', 'SDKROOT', 'IPHONEOS_DEPLOYMENT_TARGET']:
        env.pop(k, None)
    if platform == 'ios':
        env['SDKROOT'] = run(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], capture=True).strip()
        env['IPHONEOS_DEPLOYMENT_TARGET'] = '14.0'
        clang = Path(run(['xcrun', '--sdk', 'iphoneos', '-f', 'clang'], capture=True).strip())
        env['PATH'] = str(clang.parent) + os.pathsep + env['PATH']
        env['CC'] = 'clang -isysroot ios-sdk -include ios-sdk-version.h'
    elif platform == 'android':
        env['ANDROID_NDK_ROOT'] = str(ndk(sdk).parents[3])
        env['PATH'] = str(ndk(sdk) / 'bin') + os.pathsep + env['PATH']
    else:
        env['CC'] = 'clang' if platform == 'linux' else '/usr/bin/clang'
    return env

def sync(source):
    downloads = LOCAL / 'downloads'
    downloads.mkdir(parents=True, exist_ok=True)
    archive = downloads / f'openssl-{VERSION}.tar.gz'
    if not archive.exists():
        run(['curl', '-fL', '--retry', '3', URL, '-o', archive])
    if digest(archive) != SHA256:
        raise RuntimeError('源码压缩包 SHA-256 不匹配')
    signature = dict(status='跳过', reason='本机未安装 gpg')
    if shutil.which('gpg'):
        asc = Path(str(archive) + '.asc')
        run(['curl', '-fL', URL + '.asc', '-o', asc])
        keys = downloads / 'pubkeys.asc'
        run(['curl', '-fL', 'https://openssl-library.org/source/pubkeys.asc', '-o', keys])
        with tempfile.TemporaryDirectory(dir=LOCAL) as home:
            os.chmod(home, 0o700)
            run(['gpg', '--homedir', home, '--import', keys])
            status = run(['gpg', '--homedir', home, '--status-fd', '1', '--verify', asc, archive], capture=True)
            trusted = 'B146647E45A7B33947AB226B2A2C87D161692D40'
            if not any(line.startswith('[GNUPG:] VALIDSIG ') and trusted in line for line in status.splitlines()):
                raise RuntimeError('签名的主密钥不是固定的 OpenSSL 官方密钥')
            signature = dict(status='通过', primary_fingerprint=trusted)
    with tarfile.open(archive) as tar:
        prefix = f'openssl-{VERSION}/'
        members = tar.getmembers()
        if any((m.name != prefix.rstrip('/') and not m.name.startswith(prefix)) or '..' in Path(m.name).parts or m.issym() or m.islnk() for m in members):
            raise RuntimeError('源码归档路径不安全')
        if source.exists():
            for m in members:
                if m.isfile():
                    p = source / m.name[len(prefix):]
                    if not p.is_file() or hashlib.sha256(tar.extractfile(m).read()).hexdigest() != digest(p):
                        raise RuntimeError(f'已有源码与固定版本不符：{p}')
        else:
            source.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=source.parent) as temp:
                tar.extractall(temp, filter='data')
                (Path(temp) / f'openssl-{VERSION}').rename(source)
    write_json(LOCAL / 'source-verification.json', dict(openssl_version=VERSION, source_sha256=SHA256, signature=signature))

def configure(source, output, platform, cpu, sdk):
    if platform == 'windows':
        from windows_openssl import configure_windows
        return configure_windows(source, output)
    sync(source)
    output.mkdir(parents=True, exist_ok=True)
    args = config(platform, cpu, sdk)
    if platform == 'ios':
        sdk_version = run(['xcrun', '--sdk', 'iphoneos', '--show-sdk-version'], capture=True).strip().replace('.', ', ')
        (output / 'ios-sdk-version.h').write_text('#ifdef __ASSEMBLER__\n.build_version ios, 14, 0 sdk_version ' + sdk_version + '\n#endif\n', encoding='utf-8')
        sdk_link = output / 'ios-sdk'
        sdk_link.unlink(missing_ok=True)
        sdk_link.symlink_to(Path(run(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], capture=True).strip()), target_is_directory=True)
    existing = output / 'build-config.json'
    expected = dict(openssl_version=VERSION, source_sha256=SHA256, platform=platform, target_cpu=cpu, configure_args=args)
    if existing.exists() and json.loads(existing.read_text()) != expected:
        raise RuntimeError('已有构建目录配置不同，请使用新的 --output')
    # 使用相对源码路径，防止 __FILE__ 和编译器元数据嵌入本机路径。
    run(['perl', os.path.relpath(source / 'Configure', output), *args], cwd=output, env=environment(platform, sdk))
    write_json(existing, expected)

def build(source, output, platform, cpu, sdk, jobs):
    if platform == 'windows':
        from windows_openssl import build_windows
        return build_windows(source, output)
    expected = dict(openssl_version=VERSION, source_sha256=SHA256, platform=platform, target_cpu=cpu, configure_args=config(platform, cpu, sdk))
    if json.loads((output / 'build-config.json').read_text()) != expected:
        raise RuntimeError('构建配置不符')
    run(['make', f'-j{jobs}', 'build_libs'], cwd=output, env=environment(platform, sdk))
    dest = output / 'sdk'
    (dest / 'lib').mkdir(parents=True, exist_ok=True)
    for lib in LIBS:
        shutil.copyfile(output / Path(lib).name, dest / lib)
        hide_symbols(dest / lib, platform, sdk)
    # install_dev 还会安装 pkg-config 和 cmake 文件；只从上游公开头文件列表复制。
    data = run(['perl', '-I.', '-Mconfigdata', '-MJSON::PP', '-e', 'print encode_json($configdata::unified_info{generate})'], cwd=output, capture=True)
    generated = json.loads(data)
    headers = dest / 'include/openssl'
    headers.mkdir(parents=True, exist_ok=True)
    for p in (source / 'include/openssl').glob('*.h'):
        shutil.copyfile(p, headers / p.name)
    for name in generated:
        if name.startswith('include/openssl/') and name.endswith('.h'):
            shutil.copyfile(output / name, headers / Path(name).name)


def hide_symbols(archive, platform, sdk):
    if platform == 'linux':
        from linux_openssl import hide_elf_symbols
        hide_elf_symbols(archive)
    elif platform in ('macos', 'ios'):
        run(['xcrun', 'nmedit', '-p', archive])
    else:
        binary = ndk(sdk) / 'bin'
        text = run([binary / 'llvm-readelf', '-sW', archive], capture=True)
        names = set()
        for line in text.splitlines():
            c = line.split()
            if len(c) >= 8 and c[0].rstrip(':').isdigit() and c[4] in ('GLOBAL', 'WEAK') and c[6] != 'UND':
                names.add(c[7])
        with tempfile.TemporaryDirectory(dir=LOCAL) as tmp:
            listing = Path(tmp) / 'defined-symbols.txt'
            listing.write_text(''.join(n + '\n' for n in sorted(names)), encoding='utf-8')
            run([binary / 'llvm-objcopy', f'--set-symbols-visibility={listing}=hidden', archive])


def archive_members(path, coff=False):
    data = path.read_bytes()
    if not data.startswith(b'!<arch>\n'):
        raise RuntimeError('不是静态归档')
    offset = 8
    longnames = b''
    while offset < len(data):
        h = data[offset:offset+60]
        if len(h) != 60 or h[58:60] != b'`\n':
            raise RuntimeError('静态归档损坏')
        size = int(h[48:58]); name = h[:16].decode().strip(); body = data[offset+60:offset+60+size]
        if coff and (size < 0 or len(body) != size):
            raise RuntimeError('COFF 归档成员长度损坏')
        if name == '//':
            longnames = body
        elif name.startswith('/') and name[1:].isdigit():
            name = longnames[int(name[1:]):].split(b'\0', 1)[0].split(b'/\n', 1)[0].decode()
        if name.startswith('#1/'):
            length = int(name[3:]); name = body[:length].rstrip(b'\0').decode(); body = body[length:]
        if body.startswith((b'\xcf\xfa\xed\xfe', b'\x7fELF')) or (coff and body.startswith(b'\x64\x86')):
            yield name, body
        elif name not in ('/', '//', '__.SYMDEF', '__.SYMDEF SORTED'):
            raise RuntimeError(f'未知归档成员：{name}')
        offset += 60 + size + size % 2


def verify_archives(root, platform, cpu, sdk, headers_root=None):
    if platform == 'windows':
        from windows_openssl import verify_windows_archives
        return verify_windows_archives(root, headers_root)
    counts = {}
    symbols = set()
    undefined = set()
    for lib in LIBS:
        p = root / lib
        raw = p.read_bytes()
        forbidden = [b'/Users/', str(ROOT).encode(), str(Path(sdk).expanduser()).encode(), b'/Applications/', b'/Library/Developer/', b'/home/']
        if any(x in raw for x in forbidden):
            raise RuntimeError(f'{lib} 含本机绝对路径')
        count = 0
        for name, b in archive_members(p):
            count += 1
            if platform in ('macos', 'ios'):
                magic, arch, sub, typ, ncmd, length, flags, reserved = struct.unpack_from('<8I', b)
                if arch != (0x100000c if cpu == 'arm64' else 0x1000007) or typ != 1 or (platform == 'ios' and sub & 0xffffff != 0):
                    raise RuntimeError(f'{name} 架构错误')
                offset = 32; versions = []
                for _ in range(ncmd):
                    cmd, size = struct.unpack_from('<II', b, offset)
                    if cmd == 0x32:
                        versions.append(struct.unpack_from('<III' if platform == 'ios' else '<II', b, offset+8))
                    if cmd == 0x19:
                        nsects = struct.unpack_from('<I', b, offset+64)[0]
                        for i in range(nsects):
                            sec = offset+72+i*80
                            if b[sec+16:sec+32].rstrip(b'\0') in (b'__DWARF', b'__LLVM'):
                                raise RuntimeError(f'{name} 包含调试段')
                    offset += size
                expected = [(2, 14 << 16, (26 << 16) | (2 << 8))] if platform == 'ios' else [(1, (13 << 16) | (3 << 8))]
                if versions != expected:
                    raise RuntimeError(f'{name} 最低系统版本错误：{versions}')
            else:
                machine = 62 if platform == 'linux' else 183
                if b[:6] != b'\x7fELF\x02\x01' or struct.unpack_from('<H', b, 18)[0] != machine or struct.unpack_from('<H', b, 16)[0] != 1:
                    raise RuntimeError(f'{name} ELF 架构或对象类型错误')
        if not count:
            raise RuntimeError('空归档')
        counts[lib] = count
        if platform in ('macos', 'ios'):
            nm = run(['/usr/bin/nm', '-m', p], capture=True)
            for line in nm.splitlines():
                if '(undefined)' in line:
                    undefined.add(line.split()[-1].removeprefix('_'))
                if ' external ' in line and '(undefined)' not in line:
                    if 'private external ' not in line:
                        raise RuntimeError(f'符号可见性错误：{line}')
                    symbols.add(line.split()[-1].removeprefix('_'))
        else:
            readelf = 'readelf' if platform == 'linux' else ndk(sdk) / 'bin/llvm-readelf'
            syms = run([readelf, '-sW', p], capture=True)
            for line in syms.splitlines():
                cols = line.split()
                if len(cols) >= 8 and cols[0].rstrip(':').isdigit() and cols[6] == 'UND':
                    undefined.add(cols[7])
                if len(cols) >= 8 and cols[0].rstrip(':').isdigit() and cols[4] in ('GLOBAL', 'WEAK') and cols[6] != 'UND':
                    if cols[5] != 'HIDDEN':
                        raise RuntimeError(f'符号可见性错误：{line}')
                    symbols.add(cols[7])
            sections = run([readelf, '-SW', p], capture=True)
            if re.search(r'\.(?:debug|zdebug)_', sections):
                raise RuntimeError('含调试段')
    if undefined & {'dlopen', 'dlsym', 'dlclose', 'LoadLibraryA', 'LoadLibraryW', 'GetProcAddress'}:
        raise RuntimeError('存在真实动态加载函数引用')
    if missing := set(KEYS) - symbols:
        raise RuntimeError(f'缺少关键符号：{sorted(missing)}')
    bad = [s for s in symbols if re.match(r'(?:OSSL_QUIC|ossl_quic_(?:conn|channel|port|engine|reactor|stream|rx|tx|demux|tserver)|ENGINE_|DSO_METHOD_(?:dlfcn|dl|win32|vms))', s)]
    if bad:
        raise RuntimeError(f'禁用功能仍有定义：{bad}')
    headers = (headers_root or root / 'include') / 'openssl/configuration.h'
    if not headers.exists():
        raise RuntimeError('缺少本平台的配置头文件')
    macros = headers.read_text(encoding='utf-8')
    for feature in ['DSO', 'ENGINE', 'AUTOLOAD_CONFIG', 'QUIC', 'SSL3', 'WEAK_SSL_CIPHERS']:
        if not re.search(r'#\s*define\s+OPENSSL_NO_' + feature + r'\b', macros):
            raise RuntimeError(f'配置未关闭 {feature}')
    for feature in ['TLS1', 'TLS1_1']:
        if re.search(r'#\s*define\s+OPENSSL_NO_' + feature + r'\b', macros):
            raise RuntimeError(f'旧协议被关闭：{feature}')
    minimum = {'ios': '逐对象 IOS minos 14.0 sdk 26.2 通过', 'macos': '逐对象 LC_BUILD_VERSION 通过', 'android': 'API 23 工具链及链接产物标记通过', 'linux': 'glibc 版本要求见 whole_archive_link.glibc_versions'}[platform]
    return dict(status='通过', archive_members=counts, architecture='逐对象通过', minimum_system=minimum, visibility='nm -m: private external' if platform in ('macos', 'ios') else ('llvm-readelf -sW: HIDDEN' if platform == 'android' else 'readelf -sW: HIDDEN'), debug_sections='无', local_paths='无', required_symbols=KEYS, dynamic_loader_references='无 dlopen/dlsym/dlclose 等引用', configured_features='禁用项及旧 TLS 协议宏检查通过', disabled_symbols='QUIC 协议实现、ENGINE、DSO 平台加载后端无定义', upstream_boundary='no-quic 保留第三方 QUIC TLS API 与兼容入口；no-dso 保留 DSO 空后端入口')

def link(root, manifest, sdk, source, executable, whole=False):
    platform = manifest['platform']; cpu = manifest['target_cpu']
    if platform == 'windows':
        from windows_openssl import link_windows
        return link_windows(root, manifest, source, executable, whole)
    inc = root.parents[1] / manifest['shared_headers'] if manifest['shared_headers'] else root / 'include'
    args = compiler(platform, cpu, sdk) + ['-std=c++20', '-g0', '-I', inc, source, '-o', executable]
    args += ['-D' + d for d in manifest['consumer_defines']]
    libs = [root / x for x in manifest['link_order']]
    if whole:
        if platform in ('macos', 'ios'):
            args += [f'-Wl,-force_load,{p}' for p in libs]
        else:
            args += ['-Wl,--whole-archive', *libs, '-Wl,--no-whole-archive']
    else:
        args += libs
    for framework in manifest['system_frameworks']:
        args += ['-framework', framework]
    args += ['-l' + x for x in manifest['system_libraries']] + manifest['consumer_link_options']
    run(args)

def fields(platform, cpu, sdk):
    m = dict(schema_version=1, openssl_version=VERSION, source_sha256=SHA256, platform=platform,
             target_cpu=cpu, configuration='release', configure_args=config(platform, cpu, sdk),
             consumer_defines=[], link_order=LIBS, system_frameworks=[], system_libraries=[],
             consumer_link_options=[], shared_headers='', shared_licenses='licenses')
    if platform == 'windows':
        from windows_openssl import windows_fields
        m.update(windows_fields())
        return m
    if platform == 'linux':
        m.update(system_libraries=['pthread'], c_runtime='glibc',
                 toolchain=run(['clang', '--version'], capture=True).splitlines()[0].strip())
        return m
    if platform == 'ios':
        m.update(minimum_ios='14.0', build_parameters=dict(CC='clang -isysroot ios-sdk -include ios-sdk-version.h', assembly_metadata='preinclude generated .build_version IOS 14.0 with xcrun SDK version; upstream sources unchanged'), sdk_version=run(['xcrun', '--sdk', 'iphoneos', '--show-sdk-version'], capture=True).strip(),
                 xcode_version=run(['xcodebuild', '-version'], capture=True).strip(),
                 toolchain=run(compiler(platform, cpu, sdk) + ['--version'], capture=True).splitlines()[0],
                 known_gaps=['仅链接验证，未在设备运行；运行时冒烟留待 OGPlay iOS App 真机验证'])
        return m
    m.update(dict(minimum_macos='13.3') if platform == 'macos' else dict(minimum_android_api=23, android_abi='arm64-v8a', ndk_version=NDK_VERSION, ndk='<NDK>'))
    return m

def check_ios_image(path):
    if run(['xcrun', 'lipo', '-archs', path], capture=True).strip() != 'arm64':
        raise RuntimeError('Expected thin iOS arm64 image')
    info = run(['xcrun', 'vtool', '-show-build', path], capture=True)
    if not all(re.search(p, info) for p in (r'platform IOS\b', r'minos 14\.0\b', r'sdk 26\.2\b')):
        raise RuntimeError('Wrong iOS image target: ' + info)

def whole_link(root, m, sdk):
    if m['platform'] == 'windows':
        from windows_openssl import whole_windows
        return whole_windows(root, m)
    LOCAL.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=LOCAL) as tmp:
        src = Path(tmp) / 'main.cpp'; exe = Path(tmp) / 'whole'
        src.write_text('int main() { return 0; }\n', encoding='utf-8')
        link(root, m, sdk, src, exe, whole=True)
        if m['platform'] == 'android':
            notes = run([ndk(sdk) / 'bin/llvm-readelf', '-n', exe], capture=True)
            if not (re.search(r'Android API:\s+23\b', notes) or ('NT_ANDROID_TYPE_IDENT' in notes and 'description data: 17 00 00 00 ' in notes)):
                raise RuntimeError('链接产物 API 标记不是 23：' + notes)
            deps = run([ndk(sdk) / 'bin/llvm-readelf', '-d', exe], capture=True)
            needed = re.findall(r'Shared library: \[(.*?)\]', deps)
        elif m['platform'] == 'linux':
            needed = re.findall(r'Shared library: \[(.*?)\]', run(['readelf', '-d', exe], capture=True))
            versions = sorted(set(re.findall(r'GLIBC_[\d.]+', run(['readelf', '-V', exe], capture=True))), key=lambda s: tuple(map(int, s[6:].split('.'))))
            return dict(status='通过', mode='--whole-archive', explicit_system_libraries=m['system_libraries'], dynamic_dependencies=needed, glibc_versions=versions)
        else:
            if m['platform'] == 'ios':
                check_ios_image(exe)
            needed = run(['/usr/bin/otool', '-L', exe], capture=True).splitlines()[1:]
            needed = [x.strip() for x in needed]
    return dict(status='通过', mode='force_load' if m['platform'] in ('macos', 'ios') else '--whole-archive', explicit_system_libraries=m['system_libraries'], dynamic_dependencies=needed)

def verify(output, platform, cpu, sdk):
    root = output / 'sdk'
    m = fields(platform, cpu, sdk)
    if platform == 'windows':
        from windows_openssl import discover_libraries, tools
        m['system_libraries'], m['system_library_probe'] = discover_libraries(root, m)
        m['toolchain'] = tools().metadata()
        m['build_configuration'] = json.loads((output / 'windows-build-evidence.json').read_text(encoding='utf-8'))
    m['verification'] = verify_archives(root, platform, cpu, sdk)
    m['whole_archive_link'] = whole_link(root, m, sdk)
    m['files'] = [record(root / p, root) for p in m['link_order']]
    write_json(output / 'ogplay-openssl-manifest.json', m)
    print('构建验证通过：', platform, cpu)

def self_test():
    assert 'no-tls1' not in OPTIONS and 'no-tls1_1' not in OPTIONS
    assert len(TARGETS) == 6 and 'no-autoload-config' in OPTIONS
    assert config('ios', 'arm64')[0] == 'ios64-xcrun'
    assert config('ios', 'arm64')[-2:] == ['--target=arm64-apple-ios14.0', '-mios-version-min=14.0']
    assert config('macos', 'x64')[-1] == '--target=x86_64-apple-macos13.3'
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / 'x'; p.write_bytes(b'abc')
        assert digest(p) == 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad'
        p.write_bytes(b'!<arch>\n')
        assert list(archive_members(p)) == []
    from windows_openssl import self_test as windows_self_test
    windows_self_test()
    print('构建工具自测通过')

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('command', nargs='?', choices=['sync', 'configure', 'build', 'verify', 'all', 'print-config'])
    p.add_argument('--self-test', action='store_true')
    p.add_argument('--platform', choices=['macos', 'android', 'windows', 'linux', 'ios'], default='macos')
    p.add_argument('--cpu', choices=['arm64', 'x64'], default='arm64')
    p.add_argument('--jobs', type=int, default=min(os.cpu_count() or 4, 12))
    p.add_argument('--source', type=Path, default=ROOT / 'openssl')
    p.add_argument('--output', type=Path)
    p.add_argument('--android-sdk', type=Path, default=DEFAULT_ANDROID_SDK)
    from windows_openssl import add_arguments, set_options
    add_arguments(p)
    a = p.parse_args()
    set_options(a)
    if a.self_test:
        self_test(); return
    if not a.command or a.jobs < 1:
        p.error('需要子命令且 --jobs 必须为正数')
    if (a.platform, a.cpu) not in TARGETS:
        p.error('不支持的平台与 CPU 组合')
    started = time.monotonic()
    output = (a.output or LOCAL / f'{a.platform}-{a.cpu}').resolve(); source = a.source.resolve()
    if a.command == 'print-config':
        print(json.dumps(fields(a.platform, a.cpu, a.android_sdk), ensure_ascii=False, indent=2))
    elif a.command == 'sync':
        sync(source)
    else:
        if a.command in ('configure', 'all'):
            configure(source, output, a.platform, a.cpu, a.android_sdk)
        if a.command in ('build', 'all'):
            build(source, output, a.platform, a.cpu, a.android_sdk, a.jobs)
        if a.command in ('verify', 'all'):
            verify(output, a.platform, a.cpu, a.android_sdk)
            if a.platform == 'ios':
                path = output / 'ogplay-openssl-manifest.json'
                manifest = json.loads(path.read_text(encoding='utf-8'))
                manifest['elapsed_seconds'] = round(time.monotonic() - started, 3)
                write_json(path, manifest)

if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, OSError, subprocess.CalledProcessError) as e:
        sys.exit(f'失败：{e}')
