"""Prior Codex parser stamps for exact, compatible source fingerprints."""

# ruff: noqa: INP001 - standalone scripts share this stamp table

# The freezer's retained-history check refuses more cases. For cases it still
# admits, the derived data is identical and revalidation runs the new check.
# Preserve the stamps from main at 652092274, which supplied the merged runtime.
# A full AST fingerprint lets later semantic changes invalidate packets as usual.
# Python 3.12, 3.13/3.14 and 3.15 render these ASTs differently.
COMPATIBLE_PARSER_STAMPS: dict[str, str] = {
    "e42c57d2b33727827d3f1cd82b42f5feaa7bbd60e356f9e798eb71d4b9c1a6b6": (
        "82e5e1c852682a7f0957918210147f6e6b2c2fa7c648f23bd76f3c76af11a43d"
    ),
    "32434bedf9e09c755d9c33ccecf33efd2914316dea4fe0a4c5a61c1007b4eb0b": (
        "e50039d9c205e31d04b8cd7ac3b5929f7fff852a263d0f3ad5af53421e04f5af"
    ),
    "0b28dfceb112fd1550ee9b78bed80321cca29ba514302cfd8f883c2b29121c71": (
        "e43eaf9791f53f9453f734b6a1167bf9b0283c1c62a887c95a237aeb0e447b46"
    ),
    # The Plan page's checkout reader in io.py changed (#1214). Only the plan session join
    # calls it, the Codex derivation reads none of it, and the frozen cases revalidate.
    "a090c4040526bb03e0e733f2f7b14309d4c249772c5a1752cfcef8adb141fd03": (
        "82e5e1c852682a7f0957918210147f6e6b2c2fa7c648f23bd76f3c76af11a43d"
    ),
    "1578b4092c1fc5a262be3572a1aafa4becd7b7f3ced0e17f6c3d23a129538997": (
        "e50039d9c205e31d04b8cd7ac3b5929f7fff852a263d0f3ad5af53421e04f5af"
    ),
    "4323f865fe92fb0dca8d6b8afe59e5108c3c118315947c4b763af35516655448": (
        "e43eaf9791f53f9453f734b6a1167bf9b0283c1c62a887c95a237aeb0e447b46"
    ),
    # The Plan page's checkout reader in io.py now reads Git config continuations (#1238). Only
    # the plan session join calls it, the Codex derivation reads none of it, and the frozen
    # cases revalidate.
    "8f2a761ca887839957d3631d89eb82cf6a27f9ca4302d85ac72b4699dda2bd3b": (
        "82e5e1c852682a7f0957918210147f6e6b2c2fa7c648f23bd76f3c76af11a43d"
    ),
    "c123d7fa0a7ca8a39cd884f37200cd24a05e479e8146a1db42d7baf60d4b5a0f": (
        "e50039d9c205e31d04b8cd7ac3b5929f7fff852a263d0f3ad5af53421e04f5af"
    ),
    "8a85da22e4dc0c56084d62a3107f81d2550e5549dada123a66731aab946bb2ed": (
        "e43eaf9791f53f9453f734b6a1167bf9b0283c1c62a887c95a237aeb0e447b46"
    ),
    # The Plan page's checkout reader in io.py now reads the config forms Git accepts and looks for
    # legacy remote files (#1241, #1242). Only the plan session join calls it, the Codex
    # derivation reads none of it, and the frozen cases revalidate.
    "0717c47df353275211f45debdb7ef22aac579af32168b322e971675e4a98ae6e": (
        "82e5e1c852682a7f0957918210147f6e6b2c2fa7c648f23bd76f3c76af11a43d"
    ),
    "88e3004af912dc19011485435d22f26c1ec3661445cd3fa1d37cc7da899f0b4c": (
        "e50039d9c205e31d04b8cd7ac3b5929f7fff852a263d0f3ad5af53421e04f5af"
    ),
    "4b5fe85ab4de0619de3ff68cfdf717521b2d6da6638c5c06701d49bef1e34680": (
        "e43eaf9791f53f9453f734b6a1167bf9b0283c1c62a887c95a237aeb0e447b46"
    ),
    # The Plan page's checkout reader in io.py now leaves the origin unknown for a remote Git
    # refuses to load and a URL that is not text, control bytes included (#1244). Only the plan
    # session join calls it, the Codex derivation reads none of it, and the frozen cases
    # revalidate.
    "257fc09a9550780d1951c43a1b4f2446d9f8c37fb18a27fb598ff22fad147a48": (
        "82e5e1c852682a7f0957918210147f6e6b2c2fa7c648f23bd76f3c76af11a43d"
    ),
    "c37248b0ff5c50dcdc23c70ef2321eb34ff2c1229b415097755f43e92348ca7c": (
        "e50039d9c205e31d04b8cd7ac3b5929f7fff852a263d0f3ad5af53421e04f5af"
    ),
    "20477add4787fe61a20d5eb9bed59f922d5aeadac07b083a4d3b4851a64bba73": (
        "e43eaf9791f53f9453f734b6a1167bf9b0283c1c62a887c95a237aeb0e447b46"
    ),
    # reftable branch read for the Plan page lane join (#1237); no Codex derivation path calls it
    "093018d8e963abff854c0898fa8ef755fcad8564952440718637080d4f29c30d": (
        "82e5e1c852682a7f0957918210147f6e6b2c2fa7c648f23bd76f3c76af11a43d"
    ),
    "3857d70d9c5554d90384b1571d180c4cd1b18734a2ac28cb376551f5794de6db": (
        "e50039d9c205e31d04b8cd7ac3b5929f7fff852a263d0f3ad5af53421e04f5af"
    ),
    "d60dc38ad67ab410115d92ea72999a71ef0949fea68497faf51f63010b37d3ca": (
        "e43eaf9791f53f9453f734b6a1167bf9b0283c1c62a887c95a237aeb0e447b46"
    ),
    # Plan checkout read: follow a branch's symbolic ref as Git does, read a reftable stack once per
    # reply; no Codex derivation path calls the changed io.py names
    "b884774a06e03d92de15d25f23d3be15ddd1c9b971fd0b69889271122e5cef84": (
        "82e5e1c852682a7f0957918210147f6e6b2c2fa7c648f23bd76f3c76af11a43d"
    ),
    "8aadaadeb764d6bc4e10804ced65356c8faa09b4f5b7eede31c249598346c005": (
        "e50039d9c205e31d04b8cd7ac3b5929f7fff852a263d0f3ad5af53421e04f5af"
    ),
    "d943d48b93d1d3a27cf1d063e696f193d0fe7f997520ad70ae719cbbe04e2d8e": (
        "e43eaf9791f53f9453f734b6a1167bf9b0283c1c62a887c95a237aeb0e447b46"
    ),
    # Plan reftable retry and compat format read; no Codex derivation path calls the changed io.py
    # names
    "59a7940628ac7e337efb1c0fe380ba1457c57963f7fa0781b21a565c15b93cfe": (
        "82e5e1c852682a7f0957918210147f6e6b2c2fa7c648f23bd76f3c76af11a43d"
    ),
    "b5766f59a17a9674c4c54390ed57f4cac3c0ac37c7c9018f5059259f6403a531": (
        "e50039d9c205e31d04b8cd7ac3b5929f7fff852a263d0f3ad5af53421e04f5af"
    ),
    "b6ddc62ac1069c1270c7ca0c23116fe4315526d2dd160ceb35aa984a24d7818a": (
        "e43eaf9791f53f9453f734b6a1167bf9b0283c1c62a887c95a237aeb0e447b46"
    ),
    # Plan git reads bounded through a runner no Codex derivation path calls (#1123)
    "dd1b4e4b3668d09b17345638ff40f71e0d2824f7d684533625f7b42e07ff0eae": (
        "82e5e1c852682a7f0957918210147f6e6b2c2fa7c648f23bd76f3c76af11a43d"
    ),
    "1faccafdc17f05e2996d1465d06d756164e8b6024e2ca3dc5ea47e19d4873df1": (
        "e50039d9c205e31d04b8cd7ac3b5929f7fff852a263d0f3ad5af53421e04f5af"
    ),
    "59b63970fcd609b5ebb0ac3d40364248c205e62d03d9db2bbc274d4b6971b889": (
        "e43eaf9791f53f9453f734b6a1167bf9b0283c1c62a887c95a237aeb0e447b46"
    ),
    # CI read gh environment (telemetry off, DEBUG and overrides dropped in any case); no Codex
    # derivation calls ci_read
    "2cd621c7337ea20be192589e216d7f31213e90cfb2dc0120486e2570993f9a00": (
        "82e5e1c852682a7f0957918210147f6e6b2c2fa7c648f23bd76f3c76af11a43d"
    ),
    "3c30f832ccb1fec0913a3d578470023a9b069cb4b83985cc587032813ecf389d": (
        "e50039d9c205e31d04b8cd7ac3b5929f7fff852a263d0f3ad5af53421e04f5af"
    ),
    "ed638c057b7707d5de12986d620514fdc0c87b4ddaf6207f0a030a8a88f240ec": (
        "e43eaf9791f53f9453f734b6a1167bf9b0283c1c62a887c95a237aeb0e447b46"
    ),
    # Plan-only checkout branch reads (reftable seek, packed-refs checks) do not change Codex case
    # derivation
    "a8a8458d4631adbcd081b124963b17ebf8e9b1d9daf111d481d854a5953967f1": (
        "82e5e1c852682a7f0957918210147f6e6b2c2fa7c648f23bd76f3c76af11a43d"
    ),
    "d1aa4bdc2979e1f1608ba61e41f945aefd7b3f2a1e3b8a683799f6dc9acc5adf": (
        "e50039d9c205e31d04b8cd7ac3b5929f7fff852a263d0f3ad5af53421e04f5af"
    ),
    "cc9e2aa8f38f7413ddaf96b1c7272dba3efc6a5607b64b345abd4ecddeb5c6ac": (
        "e43eaf9791f53f9453f734b6a1167bf9b0283c1c62a887c95a237aeb0e447b46"
    ),
    # Plan checkout discovery stops at bare repositories and excludes private paths first; no Codex
    # derivation path calls it
    "a44859d142e8b1479adf78102b3e9f001e773b89dd8aed02d524f6192aa03acf": (
        "82e5e1c852682a7f0957918210147f6e6b2c2fa7c648f23bd76f3c76af11a43d"
    ),
    "a85213a63e479ea207761ecedc0a891111083c7f5e61203fa500d260b99fb21d": (
        "e50039d9c205e31d04b8cd7ac3b5929f7fff852a263d0f3ad5af53421e04f5af"
    ),
    "be4d2bae9d00f28962319befbb9c2c73eb3f0f32a40bb55739b2be6ffd1cc9d0": (
        "e43eaf9791f53f9453f734b6a1167bf9b0283c1c62a887c95a237aeb0e447b46"
    ),
    # Plan session checkout validates its discovery marker and effective Git layout; no Codex case
    # derivation caller.
    "8c785a7c6e6ab7495a07138ca714a5ded7e9157e45f8bfca0d013656c7ca0336": (
        "82e5e1c852682a7f0957918210147f6e6b2c2fa7c648f23bd76f3c76af11a43d"
    ),
    "9d6b2f8f1cabfa51dfbbfdcd18d4fd34154e8797fbb6bd80f39920577a3bf993": (
        "e50039d9c205e31d04b8cd7ac3b5929f7fff852a263d0f3ad5af53421e04f5af"
    ),
    "34dd717b66e32d08886a11010cf04e196e1ec677e38467d5ec52c48040e59109": (
        "e43eaf9791f53f9453f734b6a1167bf9b0283c1c62a887c95a237aeb0e447b46"
    ),
    # The Plan page reports unreadable harness stores; the frozen Codex case derivation does not
    # call discover or _rollouts in collectors/codex.py
    "f59a99475aba02e07ce5a535328257a832fbc68ac9078d2bc28c65876e81a075": (
        "82e5e1c852682a7f0957918210147f6e6b2c2fa7c648f23bd76f3c76af11a43d"
    ),
    "6df97f8200f2a92528e3c891b86b9afb20e2f586986c06b636418d279f4a20df": (
        "e50039d9c205e31d04b8cd7ac3b5929f7fff852a263d0f3ad5af53421e04f5af"
    ),
    "e1ba9a35c413555a171062a003810ca609b8b03368049a72c67354878e082ba7": (
        "e43eaf9791f53f9453f734b6a1167bf9b0283c1c62a887c95a237aeb0e447b46"
    ),
    # Plan reports sessions the default window leaves out; the frozen Codex case derivation calls
    # transcript_turn_end and never codex.collect
    "b79948fb30d6767ddebc52e93731fab9f079da805059930854205d1d685878dc": (
        "82e5e1c852682a7f0957918210147f6e6b2c2fa7c648f23bd76f3c76af11a43d"
    ),
    "8a6249f29165c05e8f2a76094a3af303cf30a0a86223dadd523106ea194cb99e": (
        "e50039d9c205e31d04b8cd7ac3b5929f7fff852a263d0f3ad5af53421e04f5af"
    ),
    "586ad8dad736f86453871d5a8a506e8f4809a7a267e536218260b6fe29c5feaa": (
        "e43eaf9791f53f9453f734b6a1167bf9b0283c1c62a887c95a237aeb0e447b46"
    ),
    # claude_data.analyze_transcript records Claude write and edit calls for the Work map join; no
    # Codex derivation path calls it
    "cad6382d0f64687eab1740b46ce89fad57755a877ba4f36985015c7e44bfc11a": (
        "1d9e096c2b634df4327cdc52d26b6fcec3c551821fd37d2cc1885f23beb832e8"
    ),
    "a6eb920d158ca171990589d5efb5440332421f960bed69bd861d0b6d5b423893": (
        "45b6ccba7bfa56acc500d85e71c25785297b4f8ce8a2bf6d23d8c4ec176104e5"
    ),
    "8817472b33be1c76c538a8fa396c70c4632b7bb59e21993d3f943d1f182494cb": (
        "7aace3578f55e3a55180c574fbcf3f1ec83f7780dac45eb69f0e82e0f1b3f078"
    ),
    # claude_data.session_title's fallback skips harness text (#1355); only Claude Code's
    # analyze_transcript calls it, never a Codex derivation path
    "0459e73588092c1e500b5ceef2107ac80702ff05e2c91fb676944cd03bb64958": (
        "1d9e096c2b634df4327cdc52d26b6fcec3c551821fd37d2cc1885f23beb832e8"
    ),
    "2e73ff766c3e2590acbc398d1b7c2ded500e2b4edbd166920ec7fb2e9fa516c4": (
        "45b6ccba7bfa56acc500d85e71c25785297b4f8ce8a2bf6d23d8c4ec176104e5"
    ),
    "00a9d38bac827f5804f1b26c3c0d99354bd18fe665003a486cd893e19f2d80c2": (
        "7aace3578f55e3a55180c574fbcf3f1ec83f7780dac45eb69f0e82e0f1b3f078"
    ),
    # records.peer_prompt and the peer branch of transcripts.first_prompt (#1354); the Codex case
    # derivation never calls first_prompt or peer_prompt, only the board collector does
    "6da5008628daa9dd324c08676d9a3afdc5d62f62066e5700259a16f9e3319e09": (
        "1d9e096c2b634df4327cdc52d26b6fcec3c551821fd37d2cc1885f23beb832e8"
    ),
    "f66183b4c03358b63d8ca6e18ee15567e6f7c64aa8df5afaa2a6ca4bf69b5451": (
        "45b6ccba7bfa56acc500d85e71c25785297b4f8ce8a2bf6d23d8c4ec176104e5"
    ),
    "1a4fdc0c0a5ddf0669fd8b889ee0e77fa2e99fc20af3c1ec3be52bbe3179783b": (
        "7aace3578f55e3a55180c574fbcf3f1ec83f7780dac45eb69f0e82e0f1b3f078"
    ),
    # sent-prompt joins records.PROMPT_SOURCES and reading.adopted_prompt skips it (#1354);
    # mark_abstention reads PROMPT_SOURCES only to refuse prompt-sourced revisions, and no frozen
    # Codex packet carries a goal_source
    "13bbab0bbe6ab9299a87774f6af13fdd43211cbc1966fc41ebd91cb9136c4a9e": (
        "1d9e096c2b634df4327cdc52d26b6fcec3c551821fd37d2cc1885f23beb832e8"
    ),
    "76bd8b5f5a2c41e685341abe6d74abcdfbd527b6ffec07696586feafe81c6204": (
        "45b6ccba7bfa56acc500d85e71c25785297b4f8ce8a2bf6d23d8c4ec176104e5"
    ),
    "dd1d7887d2163d8fb558090f6d487646b5555c0c26961d243996eaf19100f66e": (
        "7aace3578f55e3a55180c574fbcf3f1ec83f7780dac45eb69f0e82e0f1b3f078"
    ),
    # Work map session ancestry checks private names in readable link text after permission denial.
    # Codex case derivation does not call the Work map ancestry functions.
    "9df927b22caffe30524b884dc7bd202a229fdeffe4d19565db262e905aedb736": (
        "1d9e096c2b634df4327cdc52d26b6fcec3c551821fd37d2cc1885f23beb832e8"
    ),
    "cc042026513a42875ed7e1df605e27dd929d90f0fc07bd3daef850564bdbec0e": (
        "45b6ccba7bfa56acc500d85e71c25785297b4f8ce8a2bf6d23d8c4ec176104e5"
    ),
    "e60f072fdf76f05bc9d1aef62cb9e32d7133ffe21d4138624752921b0b3faa9d": (
        "7aace3578f55e3a55180c574fbcf3f1ec83f7780dac45eb69f0e82e0f1b3f078"
    ),
    # Work map checks protected Git configuration for discovered bare checkouts. Codex case
    # derivation does not use Work map checkout or source reads.
    "6ddff5b6be431841eb0671b7a7013c20a54db9e9cf8c8add43717df0bf9401e0": (
        "1d9e096c2b634df4327cdc52d26b6fcec3c551821fd37d2cc1885f23beb832e8"
    ),
    "332c92448a0ded803db522d69bd58dcca1e32cafa6404f912569aa76a0039a0a": (
        "45b6ccba7bfa56acc500d85e71c25785297b4f8ce8a2bf6d23d8c4ec176104e5"
    ),
    "8c6b1bb77f04bea17bb17d749c7e3f1e3f1ebae7830c446d5ea9780e09d3c44d": (
        "7aace3578f55e3a55180c574fbcf3f1ec83f7780dac45eb69f0e82e0f1b3f078"
    ),
    # Work map guards the protected Git config walk and refuses ambiguous policy inputs. Codex case
    # derivation does not call the protected config reader.
    "0d53b08bee4d22d1d30bf09f1fd49d9ac426c7c325723dbd96f7c82ecc1e3116": (
        "1d9e096c2b634df4327cdc52d26b6fcec3c551821fd37d2cc1885f23beb832e8"
    ),
    "08879edc67987bac1bb9baa6c84457b2aae9d64a874270d8000aa8b03bae942f": (
        "45b6ccba7bfa56acc500d85e71c25785297b4f8ce8a2bf6d23d8c4ec176104e5"
    ),
    "1f534a10a6601311d4c96c3c067d81ac3b3328e25c34bfa41557f3dd6105a403": (
        "7aace3578f55e3a55180c574fbcf3f1ec83f7780dac45eb69f0e82e0f1b3f078"
    ),
    # records.secret_values added for the status screen; no Codex derivation path calls it
    "21837df02f0fcabd689de1705345cbc352aca29c4f20ecf537b2f6350684f7b0": (
        "1d9e096c2b634df4327cdc52d26b6fcec3c551821fd37d2cc1885f23beb832e8"
    ),
    "22e1d3f04b2a6c99cfa7cdb4fbbb2c3cf32cdc9af36d67e6c8c67c4b81f3b9f7": (
        "45b6ccba7bfa56acc500d85e71c25785297b4f8ce8a2bf6d23d8c4ec176104e5"
    ),
    "0d051757fc725b3a56ed785fceb90ab2d51e454bfe3cb0f94623086ca2b365ab": (
        "7aace3578f55e3a55180c574fbcf3f1ec83f7780dac45eb69f0e82e0f1b3f078"
    ),
    # Paseo HTTP marker, idle timeout and connection cap are used only by the board listener.
    "3a8af3a8b0e0d6c7a8ed6843cf49fb99609a511fb05d518dcf1e065bed11257c": (
        "1d9e096c2b634df4327cdc52d26b6fcec3c551821fd37d2cc1885f23beb832e8"
    ),
    "4842430c980880ba3c1b9a9507a64b6ef7e7cc38191be3228c0a10d6d0fa3e15": (
        "45b6ccba7bfa56acc500d85e71c25785297b4f8ce8a2bf6d23d8c4ec176104e5"
    ),
    "1714a67d6bae728599fd4b11184595e1d51c54af4ac58338ef207107e4c036f0": (
        "7aace3578f55e3a55180c574fbcf3f1ec83f7780dac45eb69f0e82e0f1b3f078"
    ),
    # Only tool reports expose parent read failures. Frozen cases use the unchanged tally.
    "34ae8997812f0c6249027eafaf4fa03bf987971b121274c9adf96d350668ca8b": (
        "1d9e096c2b634df4327cdc52d26b6fcec3c551821fd37d2cc1885f23beb832e8"
    ),
    "94c115ac42e6c4500fbc8240485b7e44c797ee93696011caf5cb70b4b6b99193": (
        "45b6ccba7bfa56acc500d85e71c25785297b4f8ce8a2bf6d23d8c4ec176104e5"
    ),
    "003a95da8162012042ede3388c004ba1729e8f873e7b093a8ecc46a9326c7b80": (
        "7aace3578f55e3a55180c574fbcf3f1ec83f7780dac45eb69f0e82e0f1b3f078"
    ),
    # Paseo panel drafts and stale checks: an uncached first-prompt line read, first_prompt_words,
    # and final-output dating in semantic_history.update; no Codex case derivation path calls them
    "61dc88681e68b0d9394409d342e94079dce8505fe728fdb31128f632f50153cc": (
        "1d9e096c2b634df4327cdc52d26b6fcec3c551821fd37d2cc1885f23beb832e8"
    ),
    "83fd432e439651a7b6ba99598c9b176f9b67e876d1f9eec7abcfdf2e25093d27": (
        "45b6ccba7bfa56acc500d85e71c25785297b4f8ce8a2bf6d23d8c4ec176104e5"
    ),
    "938d50716af410f217f83948c49f862e93410c37959c62e3896941b6870af641": (
        "7aace3578f55e3a55180c574fbcf3f1ec83f7780dac45eb69f0e82e0f1b3f078"
    ),
    # Paseo fix round: first-message words from the opening record, first_prompt_cut and final-
    # answer dating at the newest stop; no Codex case derivation path calls them
    "6d3d8a561b1f3d3156d49b17826066bc8884ae94eea190e00162baeaa54b875e": (
        "1d9e096c2b634df4327cdc52d26b6fcec3c551821fd37d2cc1885f23beb832e8"
    ),
    "a3b617ef898ea55275756275576479cf04a5e321eac021fb4f5445e493f869e7": (
        "45b6ccba7bfa56acc500d85e71c25785297b4f8ce8a2bf6d23d8c4ec176104e5"
    ),
    "80a142b395c03870e2d4f7ed3c58bba87836099b505ebe6b490f844b993990fa": (
        "7aace3578f55e3a55180c574fbcf3f1ec83f7780dac45eb69f0e82e0f1b3f078"
    ),
    # the cutoff says which helper records were read and names a stage's unshown result; the Codex
    # derivation does not read cutoff text
    "c30f4bd329be3f41b67c9e301a818abdc12fec65055070c8886a547219116138": (
        "1d9e096c2b634df4327cdc52d26b6fcec3c551821fd37d2cc1885f23beb832e8"
    ),
    "2a846bd0c59f37397bc28669839b21ab5dee49f3453bb50374abc25e3af25e81": (
        "45b6ccba7bfa56acc500d85e71c25785297b4f8ce8a2bf6d23d8c4ec176104e5"
    ),
    "0ee0f13cb4e1ee30b0f1d956c61125487da0edbc572025c49b8cc680052e9d83": (
        "7aace3578f55e3a55180c574fbcf3f1ec83f7780dac45eb69f0e82e0f1b3f078"
    ),
    # reading.unsettled_direction and the new reading.answers_agent_question leave out the reader's
    # answer to the agent's question; no Codex derivation path calls either
    "ed7cd3eecd5551e7d80a86c5e5df1b9859437424277169b91e2c75dabc2ea7cf": (
        "1d9e096c2b634df4327cdc52d26b6fcec3c551821fd37d2cc1885f23beb832e8"
    ),
    "c04a1ca875bea4793c86add0c50ef8f4c334bf6f4f1706a4a5657b91d8424bf1": (
        "45b6ccba7bfa56acc500d85e71c25785297b4f8ce8a2bf6d23d8c4ec176104e5"
    ),
    "228d43e064c7684a24a42a7de443816578c165615dd998d312999c8bf1010059": (
        "7aace3578f55e3a55180c574fbcf3f1ec83f7780dac45eb69f0e82e0f1b3f078"
    ),
    # Only Google send model checks changed in mark_abstention.py. Codex case derivation never calls
    # them.
    "4635d47e4ede0cc9baddc799051a744501728984c2a15039dd29df3ce775dc3d": (
        "3994721813a7b76f5663aed60930eb7fafc7ccedf7639991baccabb1e1fea03b"
    ),
    "1f5ba3fc5c97b7b6ecfebafa30c287fff9713ccaad5f137a4ee41a53131cdb57": (
        "d52501633d6d903d624ea00da4f0f69b1376830a6f741ada10e08619f3c8c7b7"
    ),
    "24834b126fcf33f8999c2393b1a8459a27a2e4cfef966e0429c4e9918a0cf0e4": (
        "b7ce4e93c11acd940b05d7258c39db140ea9edbb48e2a14908fc3c8eab37dbb1"
    ),
    # Only the Google send refusal changed. Codex case derivation never calls _check_google_model.
    "1a8f77355620d7077898aeddb006857ac252319270eebea45b77c606ef865159": (
        "3994721813a7b76f5663aed60930eb7fafc7ccedf7639991baccabb1e1fea03b"
    ),
    "75b4dd369cedc5b91025d197f8a3f240d0e35dd49f7535c0f56251e89a32b5a9": (
        "d52501633d6d903d624ea00da4f0f69b1376830a6f741ada10e08619f3c8c7b7"
    ),
    "b29dc12cc764d900cded0326efd4a590c7b6ccc4cad149fee68b06bf8a224340": (
        "b7ce4e93c11acd940b05d7258c39db140ea9edbb48e2a14908fc3c8eab37dbb1"
    ),
    # reading.py: press-time idle sentence names a guide by title; no Codex path calls
    # press_eligibility
    "7c6d5741db6367bf67283433f69df1a349ea33c2d8bd5fd81d8b0a396b2974d4": (
        "3994721813a7b76f5663aed60930eb7fafc7ccedf7639991baccabb1e1fea03b"
    ),
    "5a23bcf92b2246525d7db545b3fe1c3c72b1b3b4330d3cc76880003f6ddf22c9": (
        "d52501633d6d903d624ea00da4f0f69b1376830a6f741ada10e08619f3c8c7b7"
    ),
    "92e313acba7e9355a44d416da9519877628df80146c482747f62acb453e4db53": (
        "b7ce4e93c11acd940b05d7258c39db140ea9edbb48e2a14908fc3c8eab37dbb1"
    ),
    # docstring-only: git_status module and io.PlanCheckout docstrings retarget SECURITY.md
    # citations to docs/security/; no names change and nothing reads __doc__
    "19cd751958a1927dfa5ffa252fa477b3e54711763fbeafd886ab69a730b81048": (
        "3994721813a7b76f5663aed60930eb7fafc7ccedf7639991baccabb1e1fea03b"
    ),
    "b89698b783798cf6b95735af0190d0905a6549d2df841950d823b520a41e0897": (
        "d52501633d6d903d624ea00da4f0f69b1376830a6f741ada10e08619f3c8c7b7"
    ),
    "7f7386545b43c74db028e4c8c79fa1fd0270506c84f2543018f79fc2c5131c85": (
        "b7ce4e93c11acd940b05d7258c39db140ea9edbb48e2a14908fc3c8eab37dbb1"
    ),
    # approve_google_send checks reviewed Google inventories only. Codex case derivation never calls
    # it.
    "14d5fd3fdaaf4cecbe3bec275246c70cea8580e8f693490b65a6d6f7ecd28767": (
        "86a2eff36e064d7488dfb0492707688b62ba76eb714546dbd7dc2e7866102214"
    ),
    "15504bc1208a27ef532bd9e12568c755dd3a9d5bb1117ac45baefa17c465c370": (
        "4255678a3fc43ca41d339ccf36644a053530381253fe6ff4f53dafa13fdbea4c"
    ),
    "e0a76fab025e93c6765cea202a13b9cf6cd7ba733532f707294bacf4b5f95ea6": (
        "d0f843f5f0ace2ad1e1eab635985b2fb9736a7ab84eb5ac289691901ba854c1e"
    ),
    # Only the dashboard's CodexGoalModel notice and pause handling and _observe_session stop result
    # changed. Offline Codex case derivation calls neither.
    "7484dc3395c816ad415ac62e04148fbce6cb05700316516ff91f696611f43e43": (
        "86a2eff36e064d7488dfb0492707688b62ba76eb714546dbd7dc2e7866102214"
    ),
    "bbaae176af8818a7ee15ed8aa53df1f7002b03ef072b4039bae27b4ab07d7713": (
        "4255678a3fc43ca41d339ccf36644a053530381253fe6ff4f53dafa13fdbea4c"
    ),
    "43ba5c936fdd7800ede79e1b115115771d6883c816a035e4a56dc670775ea4e3": (
        "d0f843f5f0ace2ad1e1eab635985b2fb9736a7ab84eb5ac289691901ba854c1e"
    ),
    # Pause handling for CodexGoalModel and project_context._observe_session runs only on dashboard
    # refresh; offline Codex case derivation never calls it.
    "bdf65403c1e7835504568b8c1c87a91f61d82e09c1cda1ad18f249dea57ae6bd": (
        "86a2eff36e064d7488dfb0492707688b62ba76eb714546dbd7dc2e7866102214"
    ),
    "ba6c7ad34904305fa9bed0ae7554dfafa4a6d33b8c20ad03b4e4a55e2152497d": (
        "4255678a3fc43ca41d339ccf36644a053530381253fe6ff4f53dafa13fdbea4c"
    ),
    "7b29ce12bed6407d0e777427920ff216b2dbcb3b34de0137dec40ea51f89c320": (
        "d0f843f5f0ace2ad1e1eab635985b2fb9736a7ab84eb5ac289691901ba854c1e"
    ),
    # Only a cited reply can reach the deleted creation wording check. The freeze returns an empty
    # reply.
    "ede53e636ccf3bc0d237027dc747f75a9e31cfba97aa15247c62ac9d99a16f18": (
        "0caa9d16825a05d12f77650934caca822d7af2f29c12934a4c4e72abe6048e71"
    ),
    "41ac9e5e370be77900a7b110ab196ca809632c6349bcbf680131cdf857aa0d5d": (
        "563daa281e0ec8e19f6d69eb189a560cdf3f09884d0a8b39b33d4738af94e056"
    ),
    "c2d783c9b6dce12a251898d6131fb58672e0d4a0ab74b08ab1f528b42883eda2": (
        "54370a38dd6138076de60d23cd518d51a6c2fadd9d60e92c608d9e2f109214c4"
    ),
    # Google send approval digest checks and the snapshot they seal are outside Codex case
    # derivation.
    "1caa4872885e6e96075ad5880594703c2240d96ae832f48478cffea1a3dc33d9": (
        "bc640096d5002a5a7a1d6e739f4bc4800028ad5e289a519d0148cf91717c3d45"
    ),
    "cf24d7da979bcf72a15f24677844dd2acab81bd63998d2dca98abfac7234d3ad": (
        "6e13f3d068dc1b3482a9eadc787a9a40a2e791c716d2755dee17af1eef25dee8"
    ),
    "3796fad20fd983aaa26970270ff8a2abbb3f7f2b2bc93ab6aad1f8f8b5b53234": (
        "3061c06038fe2a979bf6bbe9e7538e37768a24433cb5f19baacd19cc9b3da2a2"
    ),
    # Codex note checks reuse rollout identities in dashboard collection. Frozen cases call
    # transcript_turn_end, which does not call the collector or the rollout scan.
    "1c5498f4331ccdeed0a523d4174ed4f6ad78d8ff85706a9ac75de201221fe29f": (
        "f73b629ab9c6a40763a368ae88bb2bc5714077be873eeab4bd45996366f68c4c"
    ),
    "1ef7dd59c5c37dc6a72fafe4a245607ef3fa0a1b63ba5dfb081ef6ac57b019f9": (
        "4ab788477eca2b31c2436f8e2d94d502bd9a682f3236f2db0ebe43fe3c622b92"
    ),
    "a3c14bc45e84988436e99e0c76115fd6a875250fb1f19500906112e36d1b62e8": (
        "13cab85a689735c8012df12149bc05b500a6735be2862f3efdd4d8dc56595da6"
    ),
    # The Needs you fixes for unfinished background work read Claude Code launches only (#2009)
    "2b02d48680a2ed08cd0bf075ae69ee6a9b49f0cb52c7929c0872596a20a801a8": (
        "cb7b7c6de2b82c2bdac3a3546d0144b27c87c79d09770b6027ed460e8e57a8e5"
    ),
    "1b6616835c46c3789ec81baa25ca40a18ce8d4caaa480ddcd3e72bfd560902d8": (
        "c3bd606c31a4a51d0066dd7a739e302b48e498d06cdc168525eaa795b3a5b597"
    ),
    "b8a3e18da04a620fb35e77b5ab7a69e930be1cee1deaee5fecfed69ba0a289f9": (
        "838cdab57ba6afa6aa5eb3bfa7a99d05829068a81bdb8e4ea5aae10e1dda743e"
    ),
    # the uncommitted work re-read and title marks: board collection and session titles only, which
    # no Codex case reads
    "5b719cf9e920b0fe4cfa4ea4210be646246486ab22d837b583287296c8dbd4d7": (
        "cb7b7c6de2b82c2bdac3a3546d0144b27c87c79d09770b6027ed460e8e57a8e5"
    ),
    "b6ffd2eba8aadc000f0d500446e734663c2d8ff35bd953677a0f27d857509891": (
        "c3bd606c31a4a51d0066dd7a739e302b48e498d06cdc168525eaa795b3a5b597"
    ),
    "7a0dc14d707805da166da4c9188e95b81ade39580cda0de1a71d5462b816080e": (
        "838cdab57ba6afa6aa5eb3bfa7a99d05829068a81bdb8e4ea5aae10e1dda743e"
    ),
    # the project history reads remember which texts masking left unchanged; Codex cases call only
    # _redact_history, _merge and _event_from_fact, which are unchanged
    "f53f36864d08be12b0228e23b47387dab399a66e98f66ba25f5af42b62a0f37f": (
        "a28c60b606dc23f5357052c467e640780709f1cc731f6f03cff4df5f56d49d2b"
    ),
    "d063ee5166d184df53b4abbb1d7b5d0fc5d2dfd852e9c591112d363b7b227748": (
        "3ddfeb1504e0db6913e1620277c3cec166391d069ceaad90df34afb9b70fa0e9"
    ),
    "6d4fd5aa9b35c86cb39f4d132556690abb220836f685aaf4f1dde071f66d3b63": (
        "a5e43ee755ec4fc34ec75c15f2dffebe00e48e6ff95063f3f751d7f5880ce43f"
    ),
    # the default Claude reading model is Sonnet 5.6; no Codex derivation path uses that default
    "0cddaed3fec1856d879a89dc2b1b19ecffe8a6d28a463400f90a015bc3a85189": (
        "a28c60b606dc23f5357052c467e640780709f1cc731f6f03cff4df5f56d49d2b"
    ),
    "5cd01fd7823d2090c82c326961f543d1ad0d2f245ba4a9b2707dd7761c6c169d": (
        "3ddfeb1504e0db6913e1620277c3cec166391d069ceaad90df34afb9b70fa0e9"
    ),
    "34dd824029f78ea3ef31d3dee5dd95104c7a56455e56b97c4720f3b764e5ba3f": (
        "a5e43ee755ec4fc34ec75c15f2dffebe00e48e6ff95063f3f751d7f5880ce43f"
    ),
    # Which helpers stay in a cut list changed in sessions.cap_subagents_roster, which only the
    # Claude collector calls; no Codex derivation path uses it
    "f1fc3ccf60a08e13b4c32f38d2cff243f5a9faefb1d242c4335751a2cbc75d76": (
        "a28c60b606dc23f5357052c467e640780709f1cc731f6f03cff4df5f56d49d2b"
    ),
    "c3ae4beb3d18a9b9bd0fd111c5797115e3fb2cd036f2bbefcd0e9ee9dfd28c7a": (
        "3ddfeb1504e0db6913e1620277c3cec166391d069ceaad90df34afb9b70fa0e9"
    ),
    "3a1db7143d95f5760d3dc53821a5db1106d5e095ab48d790eecdca471b088d4c": (
        "a5e43ee755ec4fc34ec75c15f2dffebe00e48e6ff95063f3f751d7f5880ce43f"
    ),
}
