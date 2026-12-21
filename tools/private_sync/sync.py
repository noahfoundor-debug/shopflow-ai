import base64
import datetime as dt
import hashlib
import argparse
import json
import os
import re
import subprocess
import sys

REPO = "noahfoundor-debug/shopflow-ai"
URL = "https://github.com/" + REPO + ".git"
MAIN = "refs/heads/main"
TRACK = "refs/remotes/origin/main"
ENV = dict(os.environ, GIT_NO_REPLACE_OBJECTS="1", GIT_TERMINAL_PROMPT="0",
           GCM_INTERACTIVE="never", GH_PROMPT_DISABLED="1", GIT_NO_LAZY_FETCH="1")


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def run(*args, optional=False):
    p = subprocess.run(args, env=ENV, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=90)
    if optional and p.returncode == 1:
        return b""
    require(not p.returncode, f"{args[0]} {next((v for v in args if v in ('push', 'ls-remote')), args[1])} failed ({p.returncode})")
    return p.stdout


def git(*args, **kw):
    return run("git", *args, **kw).decode().strip()


def network(*args):
    return git("-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential",
               "-c", "http.followRedirects=false", "-c", "push.followTags=false",
               "-c", "push.autoSetupRemote=false", *args)


def private():
    data = json.loads(run("gh", "api", "--hostname", "github.com", "repos/" + REPO))
    require(data["full_name"] == REPO and data["private"] is True and data["id"] == REPO_ID
            and data["permissions"]["push"] is True and not data["archived"]
            and data["clone_url"] == URL, "repository identity/privacy/access")
    return data["id"]


def target():
    require(not git("config", "--name-only", "--get-regexp",
                    r"^(url\.|http\..*(followredirects|sslverify|extraheader)|remote\.origin\.(mirror|receivepack|proxy|push)$)",
                    optional=True), "unsafe transport configuration")
    if "origin" not in git("remote").splitlines():
        require(not git("config", "--get-regexp", "^remote[.]origin[.]", optional=True),
                "partial origin")
        return URL
    for flags in [[], ["--push"]]:
        require(git("remote", "get-url", *flags, "--all", "origin") == URL,
                "origin mismatch")
    require(git("config", "--get-all", "remote.origin.fetch") ==
            "+refs/heads/*:refs/remotes/origin/*", "unexpected fetch mapping")
    return "origin"


def remote(dest):
    lines = network("ls-remote", "--heads", dest).splitlines()
    heads = dict(line.split()[::-1] for line in lines)
    require(not heads or MAIN in heads, "missing remote main alongside other branches")
    return heads.get(MAIN)


PATTERN = re.compile(r"""(?ix)
    -----BEGIN[\w ]*PRIVATE[ ]KEY|(?:gh[pousr]_|github_pat_|sk-|AKIA|ASIA|xox[baprs]-)[\w-]{12,}
    |://[^/\s]+:[^/\s]+@|bearer\s+[\w.-]{12,}
    |(?:password|passwd|secret|token|api[_-]?key|access[_-]?key)["']?\s*[:=]\s*["']?[\w./+-]{6,}
    |(?<!\d)1[3-9]\d{9}(?!\d)|[\w.+-]+@[\w.-]+\.[a-z]{2,}
    |(?:^|\s)[A-Za-z0-9+/]{100,}|git-lfs[.]github[.]com/spec
""")
RISK = re.compile(r"(?i)(?:^|/)(?:\.env|\.ssh|\.aws|id_rsa|\.gitmodules|\.github/workflows|ops/(usage|progress)\.csv)|credential|secret|merchant|customer|私钥|商家素材")


BATCH_IMAGES = {
    ("apps/web/tests/f5-preview.png", "3e3329b12a58ca01b6ae7e838cd4c3d8f4995c86"),
    ("apps/web/tests/f5-review.png", "f54efd425b39b6c5a54bdc641b5885a982ee9327"),
}

# Synthetic browser evidence, including historical captures.
INT21_IMAGES = {
    ("apps/web/tests/screenshots/fe07-be07-real-autolabel.png", "6be0e55c23342e6440edff1200f4edc65c3846fc"),
    ("apps/web/tests/screenshots/fe07-be07-real-matched.png", "715a04a7331e36793bbcc0e4d00a34082b7f83c4"),
    ("apps/web/tests/screenshots/fe07-be07-real-matched.png", "b94a70f4b1701377648bfc9916eb368feba05fc2"),
    ("apps/web/tests/screenshots/fe07-be07-real-revoked-cleared.png", "1263669ce3857eac4defc62062afc3c82560a826"),
    ("apps/web/tests/screenshots/fe07-be07-real-revoked-cleared.png", "331747345f53e095484ce2a49109d271cfad6202"),
    ("apps/web/tests/screenshots/fe07-mock-matched.png", "21be6aef1e365b0226345a2fe9cc4401c3a82e0b"),
    ("apps/web/tests/screenshots/fe07-mock-matched.png", "252e5f8955bbbaf9d1b0962d8092a473316575d2"),
    ("apps/web/tests/screenshots/fe07-mock-matched.png", "51469dd614ace12452e4ae8ae1bf2442b51031cf"),
    ("apps/web/tests/screenshots/fe07-mock-matched.png", "d5cb6612c8217a69ca70fc151c7e84987badafad"),
    ("apps/web/tests/screenshots/fe07-mock-no-match-store-isolation.png", "0f2ac3f16cc4b7eb18536f4ca1ba54e0a6450c03"),
    ("apps/web/tests/screenshots/fe07-mock-no-match-store-isolation.png", "648f3567d97a2e1c0d6cfb0d05eed4be6237b410"),
    ("apps/web/tests/screenshots/fe07-mock-no-match-store-isolation.png", "ba0c290f21fac7005808c03a6a5a87f5a83d7594"),
    ("apps/web/tests/screenshots/fe07-mock-no-match-store-isolation.png", "d7297c5c781d5e6082e55efdf908346bad0bd569"),
    ("apps/web/tests/screenshots/fe07-mock-review-history.png", "7876bc506645d75da4843aa24623de813f42bedf"),
    ("apps/web/tests/screenshots/fe07-mock-review-history.png", "db48b851f26568ffcab74730985d8ad2d1ec8814"),
    ("apps/web/tests/screenshots/fe07-mock-review-history.png", "e5bf810d0eae81626cf10fc93b162a3946335ea2"),
    ("apps/web/tests/screenshots/fe07-mock-review-history.png", "ece0bf24356b250ab28983518e29b468b9af6eb0"),
    ("apps/web/tests/screenshots/fe07-real-intake-unregistered.png", "0b95a651ee402fc85a0bdd04c46a1ade7d903d8b"),
    ("apps/web/tests/screenshots/fe07-real-intake-unregistered.png", "97704d2544efdabd696422bd38d743e5bf629dd1"),
    ("apps/web/tests/screenshots/fe07-real-intake-unregistered.png", "d6782353c1b891b8cd47722ceec498c1a3f0ccde"),
}
IMAGES = INT21_IMAGES | BATCH_IMAGES | {
    ("apps/web/tests/fixtures/storefront.png", "002a9de78b031720584a2a535cf105ed6ba4dcd9"),
    ("apps/web/tests/screenshots/02-studio-video-timeline-slots.png", "0e840a0aee38537c2c35feb583f9187c7fa52783"),
    ("apps/web/tests/fixtures/logo.png", "0eba7052dd28518a514795287dc6aa945f0ba761"),
    ("apps/web/tests/fixtures/dish.png", "134d4b04f1939cb5eb31ba0e07502c74c80fbb0f"),
    ("apps/web/tests/screenshots/03-synthetic-placeholder.png", "2a19a2e570d03d1b358935723080d6bea0578282"),
    ("apps/web/tests/screenshots/03-real-no-video-confirm-blocked.png", "3b2c131c753ff7b634fbb4213f95249332d42ade"),
    ("apps/web/tests/fixtures/pot.png", "4cc5f6989704a8600993f8b18efc46e11da7b341"),
    ("apps/web/tests/screenshots/02-real-recommendations.png", "4eb8e7f8b7abb3e3643f22f6969034ae0360ebf8"),
    ("apps/web/tests/fixtures/interior.png", "5e0e688c4cd4e8704210efd311ae1f42ee695d66"),
    ("apps/web/tests/screenshots/01-real-shop-and-uploads.png", "63f8bc01cd754e2f48fcc115f6d2d0cd67471310"),
    ("apps/web/tests/fixtures/dish_alt.png", "92d5e0a3b2a55a04171529e65dfdf336e7f3d83a"),
    ("apps/web/tests/fixtures/person.png", "a659bfb95f0475124e30a63e70f34e6146c4362a"),
    ("apps/web/tests/fixtures/dish.png", "aa4566e93dfb054162dd59cb52d6be0be3c59a27"),
    ("apps/web/tests/fixtures/menu.png", "ad2e2e393998e788e2c17dfa804b64b35872152c"),
    ("apps/web/tests/screenshots/05-template-confirmed-no-generation.png", "aed497abb884ec0727da4bbc81b39c9e74c6d5ff"),
    ("apps/web/tests/screenshots/01-recommend-missing-and-no-video.png", "b5ce4f08d1ef1db667bd8b1b607e8d05f3c4a39e"),
    ("apps/web/tests/fixtures/dish_alt.png", "cde3a88ac65df17d43554c1a1f293baa35520d6e"),
    ("apps/web/tests/screenshots/04-no-video-confirm-blocked.png", "ec561572a3519ea43ae4d40999e36b47e4eb22d5"),
    ("apps/web/tests/fixtures/signboard.png", "f533f01573c9730a06fe730f7c6bf3d54af18cb0"),
}

BATCH_LEDGERS = {
    ("ops/progress.csv", "9fecfb60a92ed7efea5d53fc2f4d6adf3f428931"),
    ("ops/progress.csv", "cd6368ca0bdcebdc1c934a6c357a3102b2808882"),
    ("ops/usage.csv", "0e8b79f819caa3145738fe84e62f57bf0e6e7925"),
    ("ops/usage.csv", "9345de84ff06d83eddc8311379e499e28743a92c"),
}

REVIEW_LEDGERS = {
    ("ops/progress.csv", "e4e8563031312a3b6b6d028a9e5dfe9943e55e10"),
    ("ops/usage.csv", "508b5b227f091644f62c813649194268215829e8"),
    ("ops/progress.csv", "3d05f51cd72f809c5c272613050e958a10ffbee6"),
    ("ops/usage.csv", "e08b8f2a8a132da78fe1b13fa0b643b52ad4b5d1"),
}

INT11_TESTS = {
    ("apps/web/tests/industry.chrome.cjs", "0c3dd764201d3e57bb603eded4e01420192f0254"),
}

INT12_ATTRIBUTES = {
    ("contracts/.gitattributes", "734920f52f3bb6bbd3d69d7a0f3bf819c39c37ec"),
}

LEDGERS = INT12_ATTRIBUTES | BATCH_LEDGERS | REVIEW_LEDGERS | INT11_TESTS | {
    # b15ad50: reviewed integration snapshot.
    ("ops/progress.csv", "b89be6de6e118e954d9b8ca36870ecf7e071efbe"),
    ("ops/progress.csv", "180625b78e61161ab10d59f21d10a731dd5b3105"),
    ("ops/usage.csv", "1b7d61d66405bb7f88ea326ba0d82a4b74459b6f"),
    ("ops/usage.csv", "2b721103689578550162a559074005cc73157f41"),
    ("ops/progress.csv", "2f5d1deaa9cc7a8b2138539df40c2445a323ed0f"),
    ("ops/usage.csv", "998ad9ea2690000d0c04c223cd057150a7313f19"),
    ("ops/usage.csv", "9cebb1af6b47930a9cd635edf17fb36eaa9242f9"),
    ("ops/example.csv", "b785402dbe9bbcb7d54ec1ccd8d9b8b4d8a0e1f4"),
    ("ops/progress.csv", "d7763c5e7b15182211ccf07a307339b66910c4c1"),
    ("ops/progress.csv", "defa0d4174eb5e6fd236ec5778394fb32fa72fd3"),
    ("ops/example.csv", "ee45a97720d9b1dedaebd4cccbb529050c33a22f"),
}

BATCH_TOKEN_FIXTURES = {
    ("apps/web/src/app.js", "5ae90a9fa583cd739414b0a08939c5f8e4db356e"),
    ("apps/web/src/app.js", "d9e72cbafa52f085941fb2b6683554785fb91414"),
    ("apps/web/src/mock.js", "34e7fef771070ee0138eb9651999dd0cb459d3ac"),
    ("apps/web/src/mock.js", "a36179d0e4ac0cb6d90b3e70d3f9f1828b309a54"),
    ("apps/web/tests/unit.test.mjs", "8c510e79c7fc19ae714c1670540ffee4b52bb344"),
    ("apps/web/tests/unit.test.mjs", "9a8020c165f0246d4442730630b52be8dbcfd86a"),
    ("contracts/build.py", "32831d8df73077a2032c7f66a9d700ff342ceb0d"),
    ("contracts/build.py", "5f894a62411de976c716527c9e6c051cf87cdcb7"),
    ("contracts/build.py", "8dabc853d520c6990f575270bdc6662d95c09e47"),
    ("contracts/openapi.local.json", "5c5235ddcfc0896be3b638fdea14b68300017c62"),
    ("contracts/openapi.local.json", "aee1d07c051fab42ae0d765fd3c40e841e76a577"),
    ("contracts/openapi.local.json", "e02c78b90e8693f0683ac49ce9cb9764709ab24d"),
    ("services/api/batch_queue.py", "088bbf0d077d1fb2ddb979a6842f8dce7bca555d"),
    ("services/api/batch_queue.py", "3a8f037c16168c2a858bdf18bd654120071dff3c"),
    ("services/api/batch_queue.py", "f2fd014191ea50611b12f9b5c3918af9b9adcacb"),
    ("services/api/server.py", "ded7cf4a9d191830d7851e193c31631ae937e17c"),
    ("services/api/server.py", "f7e6055701cd7a4912f78217a1e47ee574665de9"),
    ("services/api/tests/batch_fixture.py", "1b2729b77fbeaad90703d4a8092cca9b8cd74d20"),
    ("services/api/tests/batch_fixture.py", "3192acaa6e034ca232ba1851d69a4aa0345822aa"),
    ("services/api/tests/batch_fixture.py", "769854047f1ab137c6efa79a98a9829793538e7a"),
    ("services/api/tests/test_batch.py", "350420a39f2a8a04fbe9bda99045612f269829ea"),
    ("services/api/tests/test_batch.py", "548fab46311f621cfb59f8e6f66235ceb1e22153"),
    ("services/api/tests/test_render_queue.py", "42d6a06ac065185f49561345c3e89a045ddacf31"),
    ("tests/qa03/run.py", "716c641e23d918ae0cf5bc9ea2668820ffe7ec99"),
}

TOKEN_FIXTURES = BATCH_TOKEN_FIXTURES | {
    # b15ad50: reviewed integration snapshot.
    ("apps/web/src/app.js", "9816b7c2a411c7623787c7b9d1dffef893e7f7d3"),
    ("apps/web/src/store.js", "456b6b3138643265a921289a5008bf77a018a4c5"),
    ("apps/web/tests/unit.test.mjs", "a00a5cda173d7c7d99393ac6b7d37c1a89c7ef41"),
    ("contracts/build.py", "23193ff89dcad7803c741f8adc993292e9f052ab"),
    ("contracts/openapi.local.json", "d99537d4f327384a8b29565997266524414e25bf"),
    ("services/api/server.py", "49dab839a34f65bf2d0365e5046628ac209ba018"),
    ("services/api/tests/manual_http_check.py", "059211bd5c67e90d4164d5e8a01600d996f556ac"),
    ("services/api/tests/test_api.py", "007393ef849d7752256aa4a2b1f3b44470f53807"),
    ("tests/qa02/test_http.py", "b99277ecc7d461ee104da4beb4ccd10c7a254d78"),
    # ea0c443: variable references, mock responses, negative authentication tests.
    ("apps/web/src/app.js", "f3851d14ce1d7d719dedc4d94e7ebec5bfbf416f"),
    ("apps/web/tests/unit.test.mjs", "e4a5e6240298f26cdf568ed8fb501f81d157efef"),
    ("services/api/server.py", "5ea05885ab5de7fe9a93dd9b072ed609bf7861ad"),
    ("services/api/tests/manual_http_check.py", "f44d27b79e03f6aa08ebe13a24fe439f61f20aec"),
    ("services/api/tests/test_api.py", "eb17210628d9fce56bafe88a233e834f88fbd8b5"),
    # Earlier reviewed versions.
    ("apps/web/src/store.js", "022a0e8eae904779b17225cdee86eb41226487bc"),
    ("apps/web/src/store.js", "2907c15cc59262bb9bb075f81c36b8f8f9df4c05"),
    ("apps/web/tests/serve.py", "2dca9ac6f0ddf0e9fc08a6e4349e970825084923"),
    ("contracts/openapi.local.json", "40ab13009e035c71f6b1e7a40567cea4c345cccc"),
    ("tests/qa02/test_http.py", "52700ac12c7c595bb59d7760722212a5f9d86265"),
    ("services/api/tests/manual_http_check.py", "52d9f809b35b30a5b81e281fe07efe7283f9902c"),
    ("apps/web/src/mock.js", "59ad706edfb04dcba154e63c4bea3713c98878ae"),
    ("services/api/tests/manual_http_check.py", "64319daa5ef0d3237c1738d8dd29b79ea5812aac"),
    ("contracts/build.py", "645741ab3fed48a5052b88dffc9b121e3538b9bc"),
    ("services/api/server.py", "8b6bf9cc6764d63ebaa11c2f4b3fbb1b39ccf4ce"),
    ("apps/web/tests/unit.test.mjs", "bd8be218b57ee1848962b2174af79725e104958e"),
    ("services/api/tests/test_api.py", "ca0ffe653b936577319ad0a86111f6a461d0b76f"),
    ("apps/web/src/app.js", "d6c73c1ed118b43aff759a21a979e599ed3cace8"),
    ("services/api/tests/test_api.py", "d7734ee2d8e21ab63c0997083510af56fe6074c4"),
    ("services/api/server.py", "efef78eb2aaf353ca4eedfe4b4abe632b691f5b1"),
    ("apps/web/src/app.js", "fa839a52b8fadb11f623829cb1007c54531da82c"),
}


# Character spans in the exact decoded blobs, including a mock MP4
# filename caught by the email pattern. Other matches remain blocked.
INT11_MATCHES = {
    ("apps/web/src/app.js", "369bf2467cc891d351158077a5fd0c9012b01cdc"): {(69155, 69180), (1371, 1398), (69043, 69057)},
    ("apps/web/src/app.js", "90564a561b2bdde20558d7abbe776e30a4db4b24"): {(70687, 70701), (70799, 70824), (1405, 1432)},
    ("apps/web/src/mock.js", "07aac53e27f5f56e5996eff6db608c400a1682aa"): {(2883, 2906)},
    ("apps/web/src/slots.js", "ca72056097648d5465b33863e0951a71292039d2"): {(113204, 113215)},
    ("apps/web/src/slots.js", "df108b845e4a68f769fedb3a46cb4baf3c125411"): {(113204, 113215)},
    ("apps/web/tests/unit.test.mjs", "bba6f0aa5ead05d1d45aaeaf94d8b2039be02644"): {(37638, 37650), (4272, 4302), (39063, 39077), (37849, 37862), (34018, 34032), (15694, 15712), (38282, 38296)},
    ("apps/web/tests/unit.test.mjs", "c2bb2c6425aac50b02987c74e008252a652a41fb"): {(37638, 37650), (4272, 4302), (39063, 39077), (37849, 37862), (34018, 34032), (15694, 15712), (38282, 38296)},
    ("contracts/build.py", "401bfacfa228880de65c11872da0622245b3ab58"): {(13524, 13538)},
    ("contracts/build.py", "49c8a630dfc816b7c744738722f102cc8347b91f"): {(7393, 7407)},
    ("contracts/build.py", "bfddca3f6090ff5b694f0a94fc3182d983cbdf08"): {(10568, 10582)},
    ("contracts/build.py", "cff5534d6f1adee46e623766359ae961e4463cd6"): {(14480, 14494)},
    ("contracts/build.py", "f53b6816a5f0ed728495c88c5ebd07180d55af44"): {(9478, 9492)},
    ("contracts/catalog.identity.json", "dfb672d0541650afbc90ee58a166d54144299770"): {(127442, 127453)},
    ("contracts/industry-catalog.json", "d8ec6ecb0db2530be023b75e10bb106972a47e00"): {(34739, 34750)},
    ("contracts/openapi.local.json", "3f9bec1fbff0d993d10eb5f428c344ec2b71bcf0"): {(195133, 195149)},
    ("contracts/openapi.local.json", "d01ee3598af455b4af8c51d9d8249491857fb651"): {(196502, 196518), (293329, 293340)},
    ("contracts/openapi.local.json", "d155bc6b8168e2b5b5feaa7a2e76637f71067e39"): {(194910, 194926)},
    ("contracts/openapi.local.json", "e223e7add2145c81b330962ac5e602231fd9d7b2"): {(195374, 195390)},
    ("contracts/openapi.local.json", "ffc55f519439ad35fad94c3936f380c03aaa6ee5"): {(194910, 194926)},
    ("services/api/batch_queue.py", "58c50d8cf0286450150dc45e09e21f305d890c48"): {(14170, 14197)},
    ("services/api/batch_queue.py", "6feb934eb9afcc6deae5740296718e91eec3d135"): {(14363, 14390)},
    ("services/api/batch_queue.py", "d218c2d268feaaa7e7165d49e1ead024a8c8c9fd"): {(14425, 14452)},
    ("services/api/server.py", "2d7a9e3506329c21c12fb0d10b18b7228aba5c7e"): {(14417, 14441)},
    ("services/api/server.py", "886981819a87cc27c2727f2456a143f63cece9ae"): {(14417, 14441)},
    ("services/api/tests/batch_fixture.py", "b89538ce6f75be02983f82055b75d2c27f3623ef"): {(6153, 6170), (4998, 5015)},
    ("services/api/tests/batch_fixture.py", "c49a0ef6dc7b8f4a24c7982d479a09e54d2016da"): {(6368, 6385), (5213, 5230)},
    ("services/api/tests/batch_fixture.py", "e29e024728d819b1801677917e5ba3853c94dfe6"): {(6327, 6344), (5172, 5189)},
    ("services/api/tests/test_api.py", "100be0918db6a16acf4937cdf3c26f06cf4e563e"): {(51012, 51026), (49032, 49050), (52403, 52418), (87965, 87979), (52599, 52614), (53871, 53885)},
    ("services/api/tests/test_api.py", "166ab9e0c85a3544359d79f68b701f0e9fdc1e46"): {(50926, 50941), (51122, 51137), (49535, 49549), (47555, 47573), (52394, 52408), (86443, 86457)},
    ("services/api/tests/test_api.py", "60ce8960d4bb5f552b518fcd05f48d2557cefd11"): {(49028, 49046), (52595, 52610), (52399, 52414), (87916, 87930), (53867, 53881), (51008, 51022)},
    ("services/api/tests/test_render_queue.py", "2ea81c018184e3739898cf293bb3fa106f336a62"): {(23758, 23777), (4522, 4539), (4750, 4767)},
    ("services/api/tests/test_render_queue.py", "89e5f608ae652522f0064e5f76ba5f5ac208c9ad"): {(4716, 4733), (23687, 23706), (4488, 4505)},
    ("services/api/tests/test_render_queue.py", "d64727787f6eefb69439f5586bb7e32f5473c938"): {(2473, 2490), (20656, 20675), (2701, 2718)},
}

INT12_MATCHES = {
    ("apps/web/src/app.js", "eb8109ae846897e1b9e9e27f9f51f7106b5a94f8"): {(1424, 1451), (69609, 69623), (69721, 69746)},
    ("apps/web/tests/unit.test.mjs", "b3ac9411ca1487ff1ccee144df574938663d1642"): {(37638, 37650), (4272, 4302), (39063, 39077), (37849, 37862), (34018, 34032), (15694, 15712), (38282, 38296)},
    ("tests/qa06/live_http.py", "1e9b2132fdf9984f6d8d05ba904948ec1c1ebf04"): {(34226, 34240)},
    ("tests/qa06/live_http.py", "46a2e2041217b8887323d0e664e2063d14e4bc76"): {(31015, 31029)},
    ("tests/qa06/live_http.py", "c1f89f0ebde41a05548055a7295958b63d26f517"): {(35128, 35142)},
}

REGRESSION_MATCHES = {
    ("apps/web/src/app.js", "a45c91edcae191a539fe044ca8521337b81f4d0a"): {(1424, 1451), (69875, 69889), (69987, 70012)},
    ("apps/web/src/slots.js", "d5282e4a54e79d395ef74ab27a5fede5e1d86da8"): {(113204, 113215)},
    ("apps/web/tests/unit.test.mjs", "21f29fbda4ebe06189810c0e0a52430a25978ea6"): {(37638, 37650), (4272, 4302), (39063, 39077), (37849, 37862), (34018, 34032), (15694, 15712), (38282, 38296)},
    ("tests/qa06/live_http.py", "1f9a954a94682d50af1e265bdecd54728a411ef8"): {(36188, 36202)},
}

# Runtime references, catalog ID, contract examples and synthetic tests.
INT21_MATCHES = {
    ("apps/web/src/app.js", "354cb17a35c5188e958ac25e05ba677fbf2ca845"): {(1627, 1654), (70168, 70182), (70280, 70305), (112399, 112422), (114169, 114192), (115076, 115099), (116638, 116662), (117867, 117891), (118968, 118992), (120115, 120138)},
    ("apps/web/src/app.js", "a2b161524de9fa65172e477e1bacab5e2604769c"): {(1653, 1680), (70194, 70208), (70306, 70331), (97138, 97163), (121156, 121180), (121986, 122010), (124286, 124309), (125240, 125263), (126885, 126909), (129104, 129128), (130956, 130980), (132145, 132168)},
    ("apps/web/src/app.js", "b65ae43f72d15f78c37ea2c42e92c07ea8b43e79"): {(1653, 1680), (70194, 70208), (70306, 70331), (96006, 96031), (118604, 118628), (119434, 119458), (121734, 121757), (122688, 122711), (124309, 124333), (126029, 126053), (127346, 127370), (128493, 128516)},
    ("apps/web/src/app.js", "c7d18ee7f6eecb4ec8f22a8bce18e8921d6cadb7"): {(1653, 1680), (70194, 70208), (70306, 70331), (97138, 97163), (121156, 121180), (121986, 122010), (124286, 124309), (125240, 125263), (126885, 126909), (129227, 129251), (131209, 131233), (132398, 132421)},
    ("apps/web/src/mock.js", "73e2d85a71d2e286147fe7b0cc774ae2168b2e5b"): {(15720, 15743)},
    ("apps/web/src/mock.js", "7b89348a39142f458640a3f2009fe1487c7ff9d4"): {(9825, 9848)},
    ("apps/web/src/mock.js", "9a2ff5c9967c76ab54580fbf71047673d8e942c1"): {(15578, 15601)},
    ("apps/web/src/slots.js", "9290f1185825ad95e2fca5f684d0678db00bdf46"): {(113204, 113215)},
    ("apps/web/tests/unit.test.mjs", "6052ecb140c9edbca69384fd22b25400bed0c748"): {(4272, 4302), (15694, 15712), (34018, 34032), (37638, 37650), (37849, 37862), (38282, 38296), (39063, 39077)},
    ("apps/web/tests/unit.test.mjs", "6cd17a09bf6711701ac5d816d472dab8bcdef090"): {(4272, 4302), (15694, 15712), (34018, 34032), (37638, 37650), (37849, 37862), (38282, 38296), (39063, 39077)},
    ("apps/web/tests/unit.test.mjs", "b93aceb2fd653ba92e65b02fdd37ae8db313f750"): {(4272, 4302), (15694, 15712), (34018, 34032), (37638, 37650), (37849, 37862), (38282, 38296), (39063, 39077)},
    ("apps/web/tests/unit.test.mjs", "bef0853856abb27371b7ae538c26353319771db0"): {(4272, 4302), (15694, 15712), (34018, 34032), (37638, 37650), (37849, 37862), (38282, 38296), (39063, 39077)},
    ("contracts/build.py", "446ef9c016161611b9300b6c7fa6280a6a51db43"): {(14480, 14494)},
    ("contracts/build.py", "7f71e4b3084b4d8b1a14270e15727428bb040100"): {(14480, 14494)},
    ("contracts/build.py", "f03e032a678e611b3710a208fc6f429a63646ce7"): {(14480, 14494)},
    ("services/api/server.py", "8e603f05ec2bd9fa0ccb74c41c98c45127dc36ad"): {(15656, 15680)},
    ("services/api/tests/be07_acceptance.py", "fc19a0fc383a4b2fd538ec89e90c5f6e0f893ce2"): {(16002, 16022)},
}
# Temporary database fixture references a credential generated in setUpClass.
SHOP_CONTROL_MATCHES = {
    ("tests/integration/intake_shop_control.py", "22bd9e4fc76ca807fa8ab5e40f7daf387c4c137c"): {(4596, 4619)},
}
REVIEW_MATCHES = SHOP_CONTROL_MATCHES | INT21_MATCHES | REGRESSION_MATCHES | INT12_MATCHES | INT11_MATCHES | {
    ("apps/web/src/app.js", "4e9869035ff563924b8241c170e83363cc4fcc56"): {(1158, 1185)},
    ("apps/web/tests/unit.test.mjs", "8e8109acee1f00b3ba2d4c21d3173748307a6cbb"): {(4272, 4302), (15694, 15712), (34018, 34032)},
    ("services/api/batch_queue.py", "2335da29ef3d97896cf213afa90d6711362cdd3c"): {(13541, 13568)},
    ("services/api/batch_queue.py", "8089d30245f7896a62f4a2799a6943878d535771"): {(11635, 11662)},
    ("services/api/delivery.py", "8a8f57cd0dc3061bd52ef3d444c45cddbdaf61af"): {(2705, 2734), (3482, 3508)},
    ("services/api/server.py", "53ca47e18d148251a05421a3bdfd163367cf7c1f"): {(14417, 14441)},
    ("services/api/server.py", "586b7b93070ef2a01d299ca1a0d042965673a37b"): {(14417, 14441)},
    ("services/api/tests/batch_fixture.py", "cc5246a65508e8c88def83d5334c5d384af21d38"): {(3836, 3853), (5021, 5038)},
    ("services/api/tests/batch_fixture.py", "f175cb4ee04a5eb9b52015c06450d7d04d452791"): {(4626, 4643), (5781, 5798)},
    ("services/api/tests/test_batch.py", "5eaf256d2649dfa5ecf6b4fa354381b79ab535b3"): {(1976, 1993)},
    ("services/api/tests/test_batch.py", "8b32b7ad88bba9f6f5173af277439bbf521873fe"): {(1976, 1993)},
    ("services/api/tests/test_render_queue.py", "6fc2791e3c3a8181bf8e1ddb4544b70f29b324af"): {(1210, 1227), (15796, 15815)},
    ("services/api/tests/test_render_queue.py", "9f1fecd33b1f0e0ebfc8d4e27762eca5637c9e37"): {(545, 562)},
    ("services/api/tests/upgrade_check.py", "9024d321954caad5e41c646f47f1846fe889e177"): {(1041, 1062)},
    ("services/api/tests/upgrade_check.py", "ad4f1a60ac99b6ea91204cfea6baef954358836e"): {(1040, 1061)},
    ("tests/integration/result_flow.py", "6900fb300b955eb407daf9abb748b6e09045cf78"): {(1697, 1710)},
    ("tests/qa03/run.py", "2a4d315dbdcc4dfb2b87bf8571d175128b93f1f7"): {(16910, 16924)},
    ("tests/qa04/b8.py", "0a2dda1df1e6c92d4dac0769f711b977817b72f9"): {(1100, 1114)},
    ("tests/integration/result_flow.py", "47c12f7798c65d204ade810450866cda0a6963bb"): {
        (1697, 1710)
    },
    ("apps/web/src/app.js", "57ec565472a0d4ff61f7f65defcfd2603112a490"): {
        (1281, 1308), (62941, 62955), (63053, 63078)
    },
    ("apps/web/tests/unit.test.mjs", "5d02ee7b199dc066f5a34adfdd8f5a112f8514e8"): {
        (4272, 4302), (15694, 15712), (34018, 34032), (37638, 37650),
        (37849, 37862), (38282, 38296), (39063, 39077)
    },
    ("apps/web/src/store.js", "9f42a96eb402b647f2de173055d5c7e33f7637fb"): {
        (2136, 2149)
    },
    ("tests/qa04/b8.py", "fbeada07c115299233f9ab0337911f0ef1023176"): {
        (1130, 1144)
    },
    ("tests/integration/result_flow.py", "279f67d766628eec450d6e561bfa3307a9633c69"): {(1697, 1710)},
    ("tests/integration/result_flow.py", "2c968e6752dc84efdec570f23b88924b5543d0f9"): {(1697, 1710)},
    ("tests/integration/result_flow.py", "47d13d98a56900118553f288ca94cc36f551a19f"): {(1697, 1710)},
}


def merchant_record(value):
    if isinstance(value, list):
        return any(map(merchant_record, value))
    if not isinstance(value, dict):
        return False
    for key, item in value.items():
        field = key.lower().replace("_", "").replace("-", "")
        if field in {"shopname", "storename", "address", "shopaddress", "storeaddress",
                     "contact", "phone", "mobile",
                     "\u5e97\u540d", "\u5546\u5bb6\u540d\u79f0",
                     "\u95e8\u5e97\u540d\u79f0", "\u5730\u5740", "\u7535\u8bdd",
                     "\u95e8\u5e97\u5730\u5740", "\u8be6\u7ec6\u5730\u5740",
                     "\u8054\u7cfb\u7535\u8bdd", "\u8054\u7cfb\u4eba",
                     "\u624b\u673a\u53f7", "\u624b\u673a\u53f7\u7801"}:
            if isinstance(item, (str, int, float)) and str(item).strip():
                return True
        if merchant_record(item):
            return True
    return False


def inspect(data, path=""):
    oid = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
    pair = (path, oid)
    if pair in IMAGES:
        return
    if path and pair not in LEDGERS and (RISK.search(path) or PATTERN.search(path) or
                 not re.search(r"(?:\.(?:py|md|json|sql|txt|ts|tsx|mjs|js|css|html|yaml|yml)|^\.gitignore)$", path)):
        return "restricted path"
    try:
        content = data.decode()
    except UnicodeError:
        return "binary"
    if len(data) > 2000000 or re.search(rb"[\x00-\x08\x0b\x0e-\x1f\x7f]", data):
        return "binary/large"
    if path.endswith(".json"):
        try:
            if merchant_record(json.loads(content)):
                return "merchant record"
        except (ValueError, RecursionError):
            return "invalid JSON"
    for match in PATTERN.finditer(content):
        if match.span() in REVIEW_MATCHES.get(pair, ()):
            continue
        if pair in TOKEN_FIXTURES and match.group().lower().startswith("token"):
            continue
        return "sensitive pattern"


def audit(revision):
    seen = set()
    risks = set()
    commits = git("rev-list", revision).splitlines()
    for sha in commits:
        if inspect(run("git", "show", "-s", "--format=%B", sha)):
            risks.add((sha[:9], "message"))
        for row in run("git", "ls-tree", "-rz", sha).split(b"\0")[:-1]:
            meta, name = row.split(b"\t", 1)
            mode, _, oid = meta.decode().split()
            if (oid, name, mode) in seen:
                continue
            seen.add((oid, name, mode))
            path = name.decode()
            issue = "link/submodule"
            if mode in ("100644", "100755"):
                issue = inspect(run("git", "cat-file", "blob", oid), path)
            if issue:
                risks.add((path if path in ("ops/usage.csv", "ops/progress.csv")
                           else "blob-" + oid[:9], issue))
    print(len(commits), "commits,", len(seen), "path/blob pairs")
    for item in sorted(risks):
        print(*item)
    require(not risks, "history requires review")


def accepted(sha):
    require(re.fullmatch("[0-9a-f]{40}", sha) and git("rev-parse", MAIN) == sha,
            "accepted SHA differs from main")


def check_target(sha):
    accepted(sha)
    require(target() == "origin" and private() == REPO_ID, "repository changed")
    require(git("rev-parse", "--symbolic-full-name", "main@{u}") == TRACK,
            "unexpected upstream")


def sync(sha, apply):
    require(git("rev-parse", "--is-shallow-repository") == "false", "shallow")
    check_target(sha)
    old = remote("origin")
    require(old and re.fullmatch("[0-9a-f]{40}", old), "missing remote main")
    tracked = git("rev-parse", TRACK)
    git("merge-base", "--is-ancestor", tracked, old)
    git("merge-base", "--is-ancestor", old, sha)
    audit(old + ".." + sha)
    print("private", old, "->", sha)
    if not apply:
        return
    require(remote("origin") == old and git("rev-parse", TRACK) == tracked,
            "target changed")
    check_target(sha)
    if old != sha:
        network("push", "--no-follow-tags", "--recurse-submodules=no",
                "origin", sha + ":" + MAIN)
    require(remote("origin") == sha, "verification failed")
    check_target(sha)
    if tracked != sha and git("rev-parse", TRACK) == tracked:
        git("update-ref", "--no-deref", TRACK, sha, tracked)
    require(git("rev-parse", TRACK) == sha, "tracking SHA mismatch")
    print("verified private origin/main", sha)


REPO_ID = 1503835721


def api(path, body=None, method="GET"):
    args = ["gh", "api", "--hostname", "github.com", "--method", method,
            "repos/" + REPO + "/git/" + path]
    if body is None:
        return json.loads(run(*args))
    result = subprocess.run(args + ["--input", "-"], input=json.dumps(body).encode(),
                            capture_output=True, env=ENV, timeout=90)
    require(result.returncode == 0, f"REST {method} {path} failed, verify remote main")
    return json.loads(result.stdout)


def guard(sha):
    check_target(sha)
    ref = api("ref/heads/main")
    require(ref["ref"] == MAIN and ref["object"]["type"] == "commit",
            "missing main commit")
    oid = ref["object"]["sha"]
    require(re.fullmatch("[0-9a-f]{40}", oid), "invalid remote SHA")
    return oid


def actor(line):
    match = re.fullmatch(r"(.+) <([^<>]+)> ([0-9]+) ([+-][0-9]{4})", line)
    require(match, "unsupported commit identity")
    name, email, stamp, offset = match.groups()
    zone = dt.datetime.strptime(offset, "%z").tzinfo
    date = dt.datetime.fromtimestamp(int(stamp), zone)
    require(date.strftime("%z") == offset, "unsupported offset")
    return dict(name=name, email=email, date=date.isoformat())


def commit_data(raw):
    header, message = raw.decode().split("\n\n", 1)
    lines = header.split("\n")
    require(lines[0].startswith("tree ") and lines[-2].startswith("author ")
            and lines[-1].startswith("committer ")
            and all(re.fullmatch("parent [a-f0-9]{40}", x) for x in lines[1:-2]),
            "unsupported signed or extended commit")
    return dict(tree=lines[0][5:], parents=[x[7:] for x in lines[1:-2]],
                author=actor(lines[-2][7:]), committer=actor(lines[-1][10:]),
                message=message)


def plan(revision):
    pending = set(git("rev-list", "--objects", "--no-object-names", revision).splitlines())
    objects = {}

    def add(kind, oid):
        if oid not in pending:
            return
        pending.remove(oid)
        raw = run("git", "cat-file", kind, oid)
        prefix = f"{kind} {len(raw)}\0".encode()
        require(hashlib.sha1(prefix + raw).hexdigest() == oid, "local object mismatch")
        if kind == "commit":
            body = commit_data(raw)
            add("tree", body["tree"])
        elif kind == "tree":
            entries = []
            while raw:
                entry, raw = raw.split(b"\0", 1)
                mode, path = entry.decode().split(" ", 1)
                child, raw = raw[:20].hex(), raw[20:]
                require(mode in ("40000", "100644", "100755"), "unsupported mode")
                child_type = "tree" if mode == "40000" else "blob"
                add(child_type, child)
                entries.append(dict(path=path, mode=mode.zfill(6), type=child_type, sha=child))
            body = dict(tree=entries)
        else:
            body = dict(content=base64.b64encode(raw).decode(), encoding="base64")
        objects[oid] = (kind + "s", body)

    for oid in git("rev-list", "--topo-order", "--reverse", revision).splitlines():
        add("commit", oid)
    require(not pending, "incomplete object plan")
    return objects


def rest_sync(sha, apply):
    require(git("rev-parse", "--is-shallow-repository") == "false", "shallow")
    old = guard(sha)
    require(git("rev-parse", "--symbolic-full-name", "main@{u}") == TRACK,
            "unexpected upstream")
    tracked = git("rev-parse", TRACK)
    git("merge-base", "--is-ancestor", tracked, old)
    git("merge-base", "--is-ancestor", old, sha)
    revision = old + ".." + sha
    audit(revision)
    objects = plan(revision)
    print("REST", old, "->", sha, len(objects), "objects")
    if not apply:
        return
    if old != sha:
        require(guard(sha) == old, "target changed before upload")
        for oid, (path, body) in objects.items():
            require(api(path, body, "POST")["sha"] == oid, "REST object mismatch " + oid)
        require(guard(sha) == old and git("rev-parse", TRACK) == tracked, "target changed before update")
        result = api("refs/heads/main", dict(sha=sha, force=False), "PATCH")
        require(result["ref"] == MAIN and result["object"]["sha"] == sha, "update mismatch")
    require(guard(sha) == sha, "remote verification failed")
    if tracked != sha:
        git("update-ref", "--no-deref", TRACK, sha, tracked)
    accepted(sha)
    require(git("rev-parse", "main@{u}") == sha, "tracking verification failed")
    print("verified private origin/main", sha)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("sha")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--rest", action="store_true")
    args = parser.parse_args()
    try:
        (rest_sync if args.rest else sync)(args.sha, args.apply)
    except Exception as error:
        sys.exit(str(error) if isinstance(error, RuntimeError) else type(error).__name__)
