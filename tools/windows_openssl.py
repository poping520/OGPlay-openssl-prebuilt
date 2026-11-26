"""Windows 原生工具链、COFF 检查、整库链接和共用头文件验证。"""
from __future__ import annotations
from functools import lru_cache
import argparse
import difflib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile

LIBS = ['lib/libssl.lib', 'lib/libcrypto.lib']
_options = argparse.Namespace(llvm=None, perl=None)


def add_arguments(parser):
    parser.add_argument('--llvm', type=Path, help='LLVM 根目录；默认读取 SKIA_LLVM')
    parser.add_argument('--perl', type=Path, help='原生 Strawberry Perl 可执行文件')


def set_options(options):
    global _options
    _options = options
    tools.cache_clear()


def configure_args():
    from build_openssl import OPTIONS
    # 上游 LIB_CFLAGS 先给 /MT /Zl，最后展开 CFLAGS，故 /MD 最后生效。
    # 保留上游 /Zi；仅 SDK 副本 strip-debug，不更改原始库或上游源码。
    return ['VC-WIN64A', *OPTIONS,
            'CFLAGS=/O2 /MD /W3 /wd4090 /nologo /experimental:deterministic /pathmap:<SOURCE>=openssl', 'ASFLAGS=', 'LDFLAGS=/nologo /opt:ref']


def execute(args, cwd=None, env=None, capture=False):
    args = [str(x) for x in args]
    if env and not Path(args[0]).is_absolute():
        args[0] = shutil.which(args[0], path=env['PATH']) or args[0]
    p = subprocess.run(args, cwd=cwd, env=env, capture_output=capture, check=True)
    return p.stdout.decode('utf-8', errors='replace') if capture else None


class WindowsTools:
    def __init__(self):
        if sys.platform != 'win32':
            raise RuntimeError('Windows 构建与复验需要原生 Windows')
        llvm = _options.llvm or os.environ.get('SKIA_LLVM')
        if not llvm:
            raise RuntimeError('需要 --llvm 或 SKIA_LLVM 指定 LLVM 根目录')
        self.llvm = Path(llvm).resolve()
        for name in ['llvm-readobj', 'llvm-nm', 'llvm-objcopy', 'clang-cl']:
            if not self.tool(name).is_file():
                raise RuntimeError(f'缺少 LLVM 工具：{name}')
        vswhere = Path(os.environ['ProgramFiles(x86)']) / 'Microsoft Visual Studio/Installer/vswhere.exe'
        installation = json.loads(execute([vswhere, '-latest', '-products', '*', '-requires',
                                  'Microsoft.VisualStudio.Component.VC.Tools.x86.x64', '-format', 'json'], capture=True))
        if not installation or not installation[0]['installationVersion'].startswith('18.'):
            raise RuntimeError('需要 Visual Studio 2026 C++ 桌面工具')
        self.vs = Path(installation[0]['installationPath'])
        self.vs_version = installation[0]['installationVersion']
        batch = self.vs / 'VC/Auxiliary/Build/vcvars64.bat'
        dump = subprocess.check_output(f'cmd.exe /d /s /c ""{batch}" >nul && set"')
        self.env = {key.upper(): value for key, value in os.environ.items()}
        for line in os.fsdecode(dump).splitlines():
            key, sep, value = line.partition('=')
            if sep and key and not key.startswith('='):
                self.env[key.upper()] = value
        for key in ['CL', '_CL_', 'LINK', '_LINK_', 'CFLAGS', 'CPPFLAGS', 'CXXFLAGS', 'LDFLAGS',
                    'CC', 'CXX', 'AR', 'AS', 'ASFLAGS', 'LDLIBS', 'CROSS_COMPILE', 'OPENSSL_LOCAL_CONFIG_DIR']:
            self.env.pop(key, None)
        for key in ['LC_ALL', 'LC_CTYPE', 'LANG']:
            self.env.pop(key, None)
        self.sdk = Path(self.env['WINDOWSSDKDIR'])
        self.sdk_version = self.env['WINDOWSSDKVERSION'].rstrip('\\/')
        self.msvc = Path(self.env['VCTOOLSINSTALLDIR'])
        self.perl = Path(_options.perl or shutil.which('perl', path=self.env['PATH']) or '')
        if not self.perl.is_file():
            raise RuntimeError('需要 --perl 指定原生 Strawberry Perl')
        info = execute([self.perl, '-MConfig', '-e', 'print "$^O\n$Config{version}\n$Config{archname}\n"'],
                       env=self.env, capture=True).splitlines()
        if len(info) != 3 or info[0] != 'MSWin32' or not (self.perl.parents[1] / 'lib/Portable.pm').exists():
            # 非便携 Strawberry 通过随附的供应商清单识别。
            if len(info) != 3 or info[0] != 'MSWin32' or not (self.perl.parents[2] / 'DISTRIBUTIONS.txt').exists():
                raise RuntimeError('只接受原生 Strawberry Perl，禁止 Git/MSYS/Cygwin Perl')
        self.perl_info = info
        readme = self.perl.parents[2] / 'README.txt'
        edition = re.search(r'Strawberry Perl.*?(\d+\.\d+\.\d+\.\d+)', readme.read_text(encoding='utf-8')) if readme.exists() else None
        self.perl_distribution_version = edition[1] if edition else info[1]
        self.nasm = shutil.which('nasm', path=self.env['PATH'])
        if not self.nasm or not shutil.which('nmake', path=self.env['PATH']):
            raise RuntimeError('缺少 NASM 或 nmake；停止，不自动安装')
        self.env['PATH'] = str(self.perl.parent) + os.pathsep + self.env['PATH']

    def tool(self, name):
        return self.llvm / 'bin' / (name + '.exe')

    def portable(self, text):
        for path, token in [(self.msvc, '<MSVC>'), (self.vs, '<MSVC>'), (self.sdk, '<WindowsSDK>'),
                            (self.perl.parents[2], '<Perl>'), (Path(self.nasm).parent, '<NASM>'), (self.llvm, '<LLVM>')]:
            text = re.sub(re.escape(str(path)), lambda _: token, text, flags=re.I)
            text = re.sub(re.escape(path.as_posix()), lambda _: token, text, flags=re.I)
        return text.replace('\\', '/')

    def metadata(self):
        cl = subprocess.run([shutil.which('cl', path=self.env['PATH'])], env=self.env, capture_output=True)
        banner = (cl.stdout + cl.stderr).decode('utf-8', errors='replace')
        make = subprocess.run([shutil.which('nmake', path=self.env['PATH']), '/?'], env=self.env, capture_output=True)
        make_banner = (make.stdout + make.stderr).decode('utf-8', errors='replace')
        return dict(python_version=sys.version.split()[0], visual_studio=self.vs_version, msvc_toolset=self.env['VCTOOLSVERSION'].rstrip('\\/'),
                    compiler_version=re.search(r'19\.\d+\.\d+(?:\.\d+)?', banner)[0],
                    windows_sdk=self.sdk_version, strawberry_perl=self.perl_distribution_version, perl_version=self.perl_info[1], perl_arch=self.perl_info[2],
                    nasm_version=execute([self.nasm, '-v'], env=self.env, capture=True).strip(),
                    llvm_version=self.portable(execute([self.tool('clang-cl'), '--version'], capture=True).strip()),
                    make='nmake', make_version=re.search(r'14\.\d+\.\d+(?:\.\d+)?', make_banner)[0],
                    paths=dict(compiler='<MSVC>/bin/Hostx64/x64/cl.exe', windows_sdk='<WindowsSDK>',
                               perl='<Perl>/perl/bin/perl.exe', nasm='<NASM>/nasm.exe', llvm='<LLVM>'))


@lru_cache(maxsize=1)
def tools():
    return WindowsTools()


def windows_fields():
    return dict(link_order=LIBS, crt='MSVC /MD', shared_headers='', consumer_link_options=['/OPT:NOICF'],
                openssldir='C:/Program Files/Common Files/SSL',
                openssldir_policy='保留上游 Windows 默认受管理员权限保护的目录；不提供配置或 CA')


def configdata(output):
    t = tools()
    data = json.loads(execute([t.perl, '-I.', '-Mconfigdata', '-MJSON::PP', '-e',
        r'print encode_json({config=>\%configdata::config,target=>\%configdata::target,generate=>$configdata::unified_info{generate}})'],
        cwd=output, env=t.env, capture=True))
    data['generate'] = {name.replace('\\', '/'): value for name, value in data['generate'].items()}
    return data


def configure_windows(source, output):
    from build_openssl import sync, VERSION, SHA256, write_json
    t = tools()
    sync(source)
    output.mkdir(parents=True, exist_ok=True)
    expected = dict(openssl_version=VERSION, source_sha256=SHA256, platform='windows', target_cpu='x64',
                    configure_args=configure_args())
    path = output / 'build-config.json'
    if path.exists() and json.loads(path.read_text(encoding='utf-8')) != expected:
        raise RuntimeError('已有构建目录配置不同，请使用新的 --output')
    actual_args = [arg.replace('<SOURCE>', source.as_posix()) for arg in configure_args()]
    execute([t.perl, os.path.relpath(source / 'Configure', output), *actual_args], cwd=output, env=t.env)
    data = configdata(output)
    if data['target']['CC'] != 'cl' or data['target']['AS'] != 'nasm' or data['config']['target'] != 'VC-WIN64A':
        raise RuntimeError('未使用 VC-WIN64A / cl / NASM')
    makefile = (output / 'makefile').read_text(encoding='utf-8')
    expected_dir = 'C:\\Program Files\\Common Files\\SSL'
    if 'OPENSSLDIR_dir=\\Program Files\\Common Files\\SSL' not in makefile or 'OPENSSLDIR_dev=C:' not in makefile:
        raise RuntimeError('上游默认 OPENSSLDIR 与已审定的受保护目录不符')
    values = dict(re.findall(r'^(\w+)=(.*)$', makefile, re.M))
    flags = values['LIB_CFLAGS']
    for _ in range(4):
        flags = re.sub(r'\$\((\w+)\)', lambda m: values.get(m[1], ''), flags)
    probe = output / 'crt-check.c'
    probe.write_text('#ifndef _DLL\n#error CRT必须定义_DLL\n#endif\n#ifdef _DEBUG\n#error 不得使用调试CRT\n#endif\nint ogplay_crt_check;\n', encoding='utf-8')
    import shlex
    execute(['cl', *shlex.split(flags, posix=False), '/utf-8', '/c', probe.name, '/Focrt-check.obj'], cwd=output, env=t.env)
    execute([t.tool('llvm-objcopy'), '--strip-debug', output / 'crt-check.obj'])
    check_coff((output / 'crt-check.obj').read_bytes(), 'CRT 编译探针')
    write_json(output / 'windows-build-evidence.json', dict(
        target='VC-WIN64A', compiler='cl', assembler='nasm',
        upstream_no_shared_flags=data['target']['lib_cflags'], effective_library_cflags=flags.replace(source.as_posix(), '<SOURCE>').replace(str(source), '<SOURCE>'),
        dll_macro='实际 LIB_CFLAGS 编译检查 _DLL 已定义、_DEBUG 未定义，通过',
        sdk_postprocess='llvm-objcopy --strip-debug；仅处理 SDK 副本', openssldir=expected_dir.replace('\\', '/')))
    write_json(path, expected)


def build_windows(source, output):
    from build_openssl import VERSION, SHA256
    t = tools()
    expected = dict(openssl_version=VERSION, source_sha256=SHA256, platform='windows', target_cpu='x64',
                    configure_args=configure_args())
    if json.loads((output / 'build-config.json').read_text(encoding='utf-8')) != expected:
        raise RuntimeError('构建配置不符')
    execute(['nmake', '/nologo', 'build_libs'], cwd=output, env=t.env)
    dest = output / 'sdk'
    (dest / 'lib').mkdir(parents=True, exist_ok=True)
    for name in LIBS:
        shutil.copyfile(output / Path(name).name, dest / name)
        execute([t.tool('llvm-objcopy'), '--strip-debug', dest / name])
    counts = {name: sanitize_compiler_metadata(dest / name, source) for name in LIBS}
    from build_openssl import write_json
    evidence_path = output / 'windows-build-evidence.json'
    evidence = json.loads(evidence_path.read_text(encoding='utf-8'))
    evidence['sdk_compiler_metadata_paths'] = counts
    evidence['metadata_sanitization'] = '仅 SDK 的 compiler_flags 字符串：/pathmap 本机源码路径改为 <SOURCE>，删除已剥离的 /Zi /Fd PDB 元数据，均等长空格填充；不改源码、指令、重定位或原始库'
    write_json(evidence_path, evidence)
    copy_windows_headers(source, output)


def sanitize_compiler_metadata(archive, source):
    from build_openssl import archive_members
    original = ('/pathmap:' + source.as_posix() + '=openssl').encode('utf-8')
    neutral = b'/pathmap:<SOURCE>=openssl'
    if len(neutral) > len(original):
        raise RuntimeError('源码路径过短，无法对 SDK 构建元数据作等长中性化')
    expected = 0
    debug_token = b'/Zi /Fdossl_static.pdb'
    debug_count = 0
    for name, body in archive_members(archive, coff=True):
        count = body.count(original)
        debug_count += body.count(debug_token)
        if (count or debug_token in body) and not name.replace('\\', '/').endswith(('/libcrypto-lib-info.obj', '/libcrypto-lib-cversion.obj')):
            raise RuntimeError('本机构建参数出现在 compiler_flags 之外，拒绝改写')
        expected += count
    raw = archive.read_bytes()
    if raw.count(original) != expected or expected not in (0, 2) or raw.count(debug_token) != debug_count or debug_count not in (0, 2):
        raise RuntimeError('SDK 构建元数据路径数量不符合预期')
    # 等长替换诊断字符串，保持归档索引、所有段及重定位偏移不变。
    archive.write_bytes(raw.replace(original, neutral.ljust(len(original), b' ')).replace(debug_token, b' ' * len(debug_token)))
    return expected


def copy_windows_headers(source, output):
    headers = output / 'sdk/include/openssl'
    headers.mkdir(parents=True, exist_ok=True)
    for p in (source / 'include/openssl').glob('*.h'):
        if p.suffix != '.h':
            continue  # Windows glob 不区分大小写；排除仅 VMS 的 .H 文件。
        shutil.copyfile(p, headers / p.name)
    for name in configdata(output)['generate']:
        if name.startswith('include/openssl/') and name.endswith('.h'):
            shutil.copyfile(output / name, headers / Path(name).name)


def check_coff(body, name):
    if len(body) < 20 or struct.unpack_from('<HH', body)[0] != 0x8664:
        raise RuntimeError(f'{name} 不是 COFF x64 对象')
    sections = struct.unpack_from('<H', body, 2)[0]
    optional = struct.unpack_from('<H', body, 16)[0]
    if optional:
        raise RuntimeError(f'{name} 含可执行映像可选头，拒绝作为对象')
    defaultlibs = []
    for i in range(sections):
        offset = 20 + optional + i * 40
        if offset + 40 > len(body):
            raise RuntimeError(f'{name} 段表损坏')
        section = body[offset:offset+8].rstrip(b'\0')
        size, address = struct.unpack_from('<II', body, offset+16)
        if section.startswith(b'.debug'):
            raise RuntimeError(f'{name} 含调试段')
        if section == b'.drectve':
            text = body[address:address+size].decode('ascii')
            if re.search(r'[/\-]EXPORT:', text, re.I):
                raise RuntimeError(f'{name} 含导出指令')
            libs = re.findall(r'[/\-]DEFAULTLIB:\s*"?([^\s"]+)', text, re.I)
            allowed = {'msvcrt', 'ucrt', 'vcruntime', 'oldnames'}
            if any(lib.lower().removesuffix('.lib') not in allowed for lib in libs):
                raise RuntimeError(f'{name} 含非动态 release CRT 默认库：{libs}')
            defaultlibs += libs
    return defaultlibs


def coff_symbols(body):
    pointer, count = struct.unpack_from('<II', body, 8)
    strings = body[pointer + count * 18:]
    defined, undefined = set(), set()
    index = 0
    while index < count:
        entry = body[pointer + index * 18:pointer + (index + 1) * 18]
        if len(entry) != 18:
            raise RuntimeError('COFF 符号表损坏')
        value, section, kind, storage, auxiliaries = struct.unpack_from('<IhHBB', entry, 8)
        if storage in (2, 105):
            if entry[:4] == b'\0' * 4:
                start = struct.unpack_from('<I', entry, 4)[0]
                name = strings[start:].split(b'\0', 1)[0].decode('ascii')
            else:
                name = entry[:8].rstrip(b'\0').decode('ascii')
            (undefined if section == 0 and value == 0 else defined).add(name)
        index += 1 + auxiliaries
    return defined, undefined


def verify_windows_archives(root, headers_root=None):
    from build_openssl import archive_members, KEYS, ROOT
    t = tools()
    counts, directives = {}, set()
    symbols, undefined, members = set(), set(), []
    loader_objects, empty_dso_backends = {}, []
    for name in LIBS:
        archive = root / name
        raw = archive.read_bytes().lower().replace(b'\\', b'/')
        forbidden = ['c:/users/', 'd:/users/', '/users/', '/home/', str(ROOT), str(t.vs), str(t.sdk), str(t.perl.parents[2]), str(t.llvm)]
        for path in forbidden:
            for encoded in [path.lower().replace('\\', '/').encode(), path.lower().replace('\\', '/').encode('utf-16le')]:
                if encoded in raw:
                    raise RuntimeError(f'{name} 含本机路径：{path}')
        if b'.pdb' in raw or b'rsds' in raw:
            raise RuntimeError(f'{name} 含 PDB 引用')
        objects = list(archive_members(archive, coff=True))
        if not objects:
            raise RuntimeError('空归档')
        for member, body in objects:
            members.append(member.replace('\\', '/'))
            directives.update(check_coff(body, member))
            definitions, references = coff_symbols(body)
            loader_refs = sorted(s for s in references if re.match(r'(?:__imp_)?(?:LoadLibrary\w*|GetProcAddress)$', s))
            if loader_refs:
                loader_objects[member.replace('\\', '/')] = loader_refs
            if re.search(r'dso_(?:dl|dlfcn|win32|vms)\.obj$', member):
                if definitions or references:
                    raise RuntimeError(f'DSO 后端对象仍有实现或引用：{member}')
                empty_dso_backends.append(member.replace('\\', '/'))
        counts[name] = len(objects)
        dump = execute([t.tool('llvm-readobj'), '--file-headers', '--sections', '--coff-directives', archive], capture=True)
        if re.findall(r'^Format: (.+)$', dump, re.M) != ['COFF-x86-64'] * len(objects):
            raise RuntimeError('llvm-readobj 逐对象架构检查失败')
        if re.search(r'Name: \.(?:debug|zdebug)|[/\-]EXPORT:|\b(?:LIBCMTD?|LIBUCRTD?|MSVCRTD|UCRTD)\b', dump, re.I):
            raise RuntimeError('llvm-readobj 检出调试段、导出或错误 CRT')
        for option, result in [('--defined-only', symbols), ('--undefined-only', undefined)]:
            listing = execute([t.tool('llvm-nm'), option, '--extern-only', '--format=just-symbols', archive], capture=True)
            result.update(line.strip() for line in listing.splitlines() if line.strip() and not line.endswith(':'))
    if set(KEYS) - symbols:
        raise RuntimeError(f'缺少关键符号：{sorted(set(KEYS) - symbols)}')
    bad_symbols = sorted(s for s in symbols if re.match(r'(?:OSSL_QUIC|ossl_quic_(?:conn|channel|port|engine|reactor|stream|rx|tx|demux|tserver)|ENGINE_|DSO_METHOD_(?:dlfcn|dl|win32|vms))', s))
    compatibility_objects = {'quic_tls', 'quic_tls_api', 'quic_vlint'}
    bad_members = [s for s in members if re.search(r'(?:^|[/-])(?:quic[^/]*|eng_[^/]*|engine[^/]*)\.obj$', s, re.I)
                   and Path(s).stem.rsplit('-lib-', 1)[-1] not in compatibility_objects]
    allowed_loaders = {
        'crypto/libcrypto-lib-cryptlib.obj': ['__imp_GetProcAddress'],
        'crypto/bio/libcrypto-lib-bio_addr.obj': ['__imp_GetProcAddress', '__imp_LoadLibraryA'],
    }
    if bad_symbols or bad_members or any(allowed_loaders.get(name) != refs for name, refs in loader_objects.items()):
        raise RuntimeError(f'禁用实现或未审查的动态加载引用：{bad_symbols}, {bad_members}, {loader_objects}')
    configuration = configuration_macros(headers_root or root / 'include')
    for feature in ['DSO', 'ENGINE', 'AUTOLOAD_CONFIG', 'QUIC', 'SSL3', 'WEAK_SSL_CIPHERS']:
        if not re.search(r'#\s*define\s+OPENSSL_NO_' + feature + r'\b', configuration):
            raise RuntimeError(f'配置未关闭 {feature}')
    for feature in ['TLS1', 'TLS1_1', 'ASM', 'WINSTORE']:
        if re.search(r'#\s*define\s+OPENSSL_NO_' + feature + r'\b', configuration):
            raise RuntimeError(f'不得禁用 {feature}')
    return dict(status='通过', archive_members=counts, architecture='逐对象 COFF x64 0x8664；llvm-readobj 双重核对',
                crt='逐对象默认库仅允许动态 release CRT 或无默认库（/Zl）', default_libraries=sorted(directives),
                dynamic_crt_imports=sorted(s for s in undefined if s in {'__imp_malloc', '__imp_free', '__imp_fopen', '__imp_fclose'}),
                exports='逐对象无 /EXPORT: 指令', debug_sections='无 .debug$S/.debug$T 或其他 .debug 段',
                local_paths='无本机路径', required_symbols=KEYS, disabled_symbols='无 QUIC 协议、ENGINE、真实 DSO 后端对象及符号',
                dynamic_loader_references='DSO 后端无动态加载引用；仅保留 Windows 上游系统兼容探测',
                empty_dso_backend_objects=sorted(empty_dso_backends), windows_system_loader_references=loader_objects,
                upstream_compatibility_objects=sorted(s for s in members if Path(s).stem.rsplit('-lib-', 1)[-1] in compatibility_objects),
                upstream_compatibility_entries=sorted(s for s in symbols if s.startswith(('DSO_', 'SSL_set_quic', 'SSL_get_quic', 'SSL_provide_quic', 'SSL_process_quic', 'SSL_quic', 'SSL_is_quic'))),
                configured_features='禁用项、TLS 1.0/1.1、汇编、winstore 宏检查通过')


def link_windows(root, manifest, source, executable, whole=False, compiler='msvc', capture=False):
    t = tools()
    inc = root.parents[1] / manifest['shared_headers'] if manifest['shared_headers'] else root / 'include'
    command = ['cl'] if compiler == 'msvc' else [t.tool('clang-cl')]
    command += ['/nologo', '/std:c++20', '/MD', '/EHsc', '/utf-8', '/I' + str(inc), source,
                '/Fe' + str(executable), '/Fo' + str(executable.with_suffix('.obj'))]
    command += ['/D' + s for s in manifest['consumer_defines']]
    command += ['/link']
    command += [('/WHOLEARCHIVE:' if whole else '') + str(root / name) for name in manifest['link_order']]
    command += manifest['system_libraries'] + manifest['consumer_link_options']
    return execute(command, cwd=executable.parent, env=t.env, capture=capture)


def discover_libraries(root, manifest):
    from build_openssl import LOCAL
    # 候选仅用于有界实测；每个移除尝试都必须执行真实整库链接。
    candidates = ['ws2_32.lib', 'crypt32.lib', 'advapi32.lib', 'user32.lib', 'gdi32.lib']
    rejected = {}
    with tempfile.TemporaryDirectory(dir=LOCAL) as temp:
        path = Path(temp)
        src = path / 'main.cpp'
        src.write_text('int main() { return 0; }\n', encoding='utf-8')
        current = {**manifest, 'system_libraries': candidates.copy()}
        link_windows(root, current, src, path / 'whole.exe', True, capture=True)
        for library in candidates:
            trial = [s for s in current['system_libraries'] if s != library]
            try:
                link_windows(root, {**current, 'system_libraries': trial}, src, path / 'whole.exe', True, capture=True)
                current['system_libraries'] = trial
            except subprocess.CalledProcessError as error:
                output = (error.stdout + error.stderr).decode('utf-8', errors='replace')
                if 'LNK2019' not in output and 'LNK2001' not in output:
                    raise
                rejected[library] = sorted(set(re.findall(r'__imp_\w+', output)))
        return current['system_libraries'], dict(method='候选集整库链接成功，再逐项移除并重链',
                                                required_library_unresolved_symbols=rejected)


def whole_windows(root, manifest):
    from build_openssl import LOCAL
    t = tools()
    with tempfile.TemporaryDirectory(dir=LOCAL) as temp:
        path = Path(temp)
        src = path / 'main.cpp'
        src.write_text('int main() { return 0; }\n', encoding='utf-8')
        link_windows(root, manifest, src, path / 'whole.exe', True, capture=True)
        imports = execute([t.tool('llvm-readobj'), '--coff-imports', path / 'whole.exe'], capture=True)
        needed = sorted(set(re.findall(r'  Name: (.+)', imports)))
    return dict(status='通过', mode='/WHOLEARCHIVE', explicit_system_libraries=manifest['system_libraries'],
                dynamic_dependencies=needed)


def compare_headers(generated, shared, generated_names):
    own = {p.relative_to(generated).as_posix(): p for p in generated.rglob('*.h')}
    common = {p.relative_to(shared).as_posix(): p for p in shared.rglob('*.h')}
    if own.keys() != common.keys():
        raise RuntimeError('Windows 与共用头文件集合不一致')
    differences = []
    for name in sorted(own):
        a, b = common[name].read_bytes(), own[name].read_bytes()
        if a != b:
            if name not in generated_names:
                raise RuntimeError(f'非生成公共头文件发生差异：{name}')
            def newlines(data):
                return dict(crlf=data.count(b'\r\n'), lf=data.count(b'\n') - data.count(b'\r\n'))
            differences.append(dict(path=name, shared_newlines=newlines(a), windows_newlines=newlines(b), diff=list(difflib.unified_diff(
                a.decode('utf-8').splitlines(), b.decode('utf-8').splitlines(),
                fromfile='共用/' + name, tofile='Windows/' + name, lineterm=''))))
    return differences


def verify_windows_headers(build, headers):
    from build_openssl import LOCAL, digest
    from package_openssl_sdk import shared_header_bytes, files
    t = tools()
    data = configdata(build)
    generated = sorted(name.removeprefix('include/') for name in data['generate']
                       if name.startswith('include/openssl/') and name.endswith('.h'))
    original = build / 'sdk/include'
    for name in generated:
        if (original / name).read_bytes() != (build / 'include' / name).read_bytes():
            raise RuntimeError(f'原始 SDK 头文件与生成文件不同：{name}')
    actual = {r['path']: (headers / r['path']).read_bytes() for r in files(headers)}
    if shared_header_bytes(build) != actual:
        raise RuntimeError('共用头文件不符合 Windows 原始配置的已审查合并规则')
    differences = compare_headers(original, headers, generated)
    source_include = (build / data['config']['sourcedir'] / 'include').resolve()
    with tempfile.TemporaryDirectory(dir=LOCAL) as temp:
        root = Path(temp)
        source = root / 'headers.cpp'
        source.write_text(''.join(f'#include <{p.relative_to(headers).as_posix()}>\n' for p in sorted(headers.rglob('*.h')))
                          + 'static_assert(sizeof(BN_ULONG) == 8);\nstatic_assert(sizeof(RC4_INT) == 4);\n', encoding='utf-8')
        execute(['cl', '/nologo', '/W4', '/WX', '/std:c++20', '/MD', '/EHsc', '/utf-8',
                 '/I' + str(headers), '/c', source, '/Fo' + str(root / 'headers.obj')], cwd=root, env=t.env)
        def macros(include):
            return set(execute([t.tool('clang-cl'), '/nologo', '/std:c++20', '/MD', '/E',
                               '/clang:-dM', '/clang:--target=x86_64-pc-windows-msvc',
                               '/I' + str(include), '/I' + str(source_include), source], cwd=root, env=t.env, capture=True).splitlines())
        if macros(headers) != macros(build / 'include'):
            raise RuntimeError('共用头文件与 Windows 原始配置的预处理宏不同')
    return dict(status='通过', method='cl /W4 /WX /std:c++20 全公共头文件及类型断言；clang-cl 与 Windows 原始生成头文件全部宏相等',
                generated_headers=generated, shared_header_differences=differences,
                non_generated_headers='与原始公共头文件逐字节一致',
                configuration_sha256=digest(headers / 'openssl/configuration.h'))


def configuration_macros(headers):
    from build_openssl import LOCAL
    t = tools()
    with tempfile.TemporaryDirectory(dir=LOCAL) as temp:
        source = Path(temp) / 'config.cpp'
        source.write_text('#include <openssl/configuration.h>\n', encoding='utf-8')
        return execute([t.tool('clang-cl'), '/nologo', '/std:c++20', '/MD', '/E', '/clang:-dM',
                        '/clang:--target=x86_64-pc-windows-msvc', '/I' + str(headers), source],
                       env=t.env, capture=True)


def self_test():
    assert configure_args()[0] == 'VC-WIN64A'
    assert ' /MD ' in configure_args()[-3] and not any('--openssldir=' in s for s in configure_args())
    def object_with(section, contents):
        return struct.pack('<HHIIIHH', 0x8664, 1, 0, 0, 0, 0, 0) + struct.pack(
            '<8sIIIIIIHHI', section, 0, 0, len(contents), 60, 0, 0, 0, 0, 0) + contents
    assert check_coff(object_with(b'.drectve', b' /DEFAULTLIB:MSVCRT /DEFAULTLIB:OLDNAMES'), '测试') == ['MSVCRT', 'OLDNAMES']
    assert check_coff(object_with(b'.text', b''), '测试') == []
    from build_openssl import archive_members
    with tempfile.TemporaryDirectory() as temp:
        archive = Path(temp) / 'coff.lib'
        longname = b'crypto/libcrypto-lib-object-with-long-name.obj\0'
        def member(name, data):
            header = f'{name:<16}{0:<12}{0:<6}{0:<6}{0:<8}{len(data):<10}`\n'.encode()
            return header + data + (b'\n' if len(data) % 2 else b'')
        body = object_with(b'.text', b'')
        archive.write_bytes(b'!<arch>\n' + member('//', longname) + member('/0', body))
        assert list(archive_members(archive, coff=True)) == [(longname[:-1].decode(), body)]
        metadata = b'compiler: cl /Zi /Fdossl_static.pdb /pathmap:D:/fake/openssl=openssl'
        names = b'crypto/libcrypto-lib-info.obj\0crypto/libcrypto-lib-cversion.obj\0'
        body = object_with(b'.rdata', metadata)
        archive.write_bytes(b'!<arch>\n' + member('//', names) + member('/0', body)
                            + member('/' + str(len(names.split(b'\0')[0]) + 1), body))
        original_size = archive.stat().st_size
        assert sanitize_compiler_metadata(archive, Path('D:/fake/openssl')) == 2
        assert archive.stat().st_size == original_size
        assert b'D:/fake' not in archive.read_bytes() and b'.pdb' not in archive.read_bytes()

    for section, contents in [(b'.drectve', b' /DEFAULTLIB:LIBCMT'), (b'.drectve', b' /DEFAULTLIB:LIBUCRT'),
                              (b'.drectve', b' /EXPORT:bad'), (b'.debug$S', b'')]:
        try:
            check_coff(object_with(section, contents), '拒绝测试')
        except RuntimeError:
            pass
        else:
            raise AssertionError('未拒绝不安全的 COFF 对象')
