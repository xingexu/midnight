# Publish Midnight

1. In [PyPI publishing settings](https://pypi.org/manage/account/publishing/), add a pending trusted publisher for project `midnight-agents`, owner `xingexu`, repository `midnight`, workflow `release.yml`, environment `pypi`. For later releases use the project's publishing settings.
2. Configure the GitHub `pypi` environment for release tags and restrict creation of `v*` tags to maintainers. The publish job uses OpenID Connect. No stored API token is needed.
3. Set the same new version in `pyproject.toml` and `src/midnight_agents/__init__.py`. After review, tag the tested main commit with `v` followed by that version and push the tag.
4. The workflow builds the source distribution and wheel, checks metadata, verifies the tag against the packaged CLI and runs the tests before publishing. Check the workflow result and install in a clean environment with `pipx install midnight-agents`. Run `midnight --version` and the README demo.
5. After the first public release, switch the README and website installation commands to the verified PyPI package. The live extra is `pipx install 'midnight-agents[live]'`.
