# Winter: three ideas

Three separate projects. Each folder has its own spec, code, tests and results.

| Folder | What it does | Start with |
|:--|:--|:--|
| [Idea 1](Idea%201) | Reads furnace heat at 50 steel and copper plants from satellites, and tracks Boeing test flights and parked jets | [Plant chart](Idea%201/output/a1_observability_matrix.png), [Boeing chart](Idea%201/output/a2_dual_series_tearsheet.png) |
| [Idea 2](Idea%202) | Checks when signed-but-not-open stores at two shopping-center REITs (Whitestone, Urban Edge) will start paying rent, using city building permits | [Rent chart](Idea%202/output/sno_cash_rent_waterfall.png) |
| [Idea 3](Idea%203) | Screens existing warehouses in Silicon Valley and the East Bay for conversion to 3-15 MW edge AI sites, from grid capacity to returns | [Top-site memo](Idea%203/output/ic_memo_top_site.md) |

In every folder, `SPEC.md` says what is being built and `DIAGNOSTICS.md` lists measured results and known gaps.

## Syncing from the local folder
Run in `16_Winter`. The git records sit in `.winter-git`, not the usual `.git`.

```bash
git --git-dir=.winter-git add -A
git --git-dir=.winter-git commit -m "Describe the change"
git --git-dir=.winter-git push
```

Drafted by Claude (Anthropic), based on the direction of Shixuan Sun.
