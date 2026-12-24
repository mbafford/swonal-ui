# About this fork

`main` mirrors [brombomb/swonal-ui](https://github.com/brombomb/swonal-ui) and takes no commits. The `fork` branch is
upstream's `main` plus a short stack of commits, one per feature, that is rebased when upstream moves:

```bash
git log --oneline --reverse main..fork
```

## Update to the latest upstream

```bash
git fetch upstream
git switch main && git merge --ff-only upstream/main && git push origin main
git switch fork && git tag -f fork-before-rebase && git rebase main
# run the tests, then:
git push --force-with-lease origin fork
```

If upstream has merged one of these commits unchanged, the rebase drops it. If they changed it, use `git rebase --skip`.
`git reset --hard fork-before-rebase` undoes a rebase.

## Change something

Keep one commit per feature. Fold a fix into the commit it belongs to rather than adding one on top:

```bash
git commit --fixup <commit>
git rebase -i --autosquash main
```

To offer a commit upstream, branch from `main` and cherry-pick it with any it depends on.

## Build the kiosk

```bash
cd packages/android-kiosk
./gradlew :app:assembleRelease -PswonalVersionName=<upstream>-fork.<n> -PswonalVersionCode=<higher than installed>
```

Upstream's official APK is signed with a different key, so moving between the two means uninstalling the app, which
erases its data. Back that up first.
