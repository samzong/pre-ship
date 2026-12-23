

## [0.1.2] (2026-12-23)


### Fixes

* **push:** support trusted maintenance release tags ([#26](https://github.com/samzong/pre-ship/pull/26))



## [0.1.1] (2026-11-25)


### Features

* **push:** permit reviewed remote branch deletion (#22)


### Documentation

* **install:** pin the v0.1.0 release (#21)

## [0.1.0] (2026-11-25)


### Features

* add standalone pre-ship review gates (#1)
* **pre-ship:** run content checks on human commits (#5)
* **cli:** add per-command help and JSON output (#8)
* **cli:** add staged content preflight command (#15)
* **hook:** support the Antigravity hook protocol (#17)
* **hook:** support the Copilot CLI hook protocol (#18)


### Fixes

* **hook:** run the host guard without agent markers (#3)
* **doctor:** describe required gitleaks mode for all commits (#7)
* **doctor:** clarify external review workflow guidance (#9)
* **git:** reject agent co-author emails in commit-msg (#11)
* **git:** accept name-prefixed release tags (#14)


### Documentation

* split open-source guides and remove legacy defaults (#2)
* **pre-ship:** remove stdlib-only dependency rule (#4)
* **fixtures:** document test fixture commit recipes (#16)
