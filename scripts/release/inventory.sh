#!/usr/bin/env bash
set -euo pipefail

repo=repos/alchemmist/monori
api() {
    gh api --hostname github.com --method GET "$repo/$1" "${@:2}"
}

rules=$(api rules/branches/main --paginate --slurp | jq 'add | map({type, parameters})')
environments=$(api 'environments?per_page=100' --paginate --slurp |
    jq -c '.[] | .environments[] | {
        name, can_admins_bypass, deployment_branch_policy,
        protections: [.protection_rules[] | {type, wait_timer, prevent_self_review,
            reviewers: [.reviewers[]? | .reviewer.login // .reviewer.slug]}]
    }')

snapshot=$(set -e; while IFS= read -r env; do
    [[ -n "$env" ]] || continue
    name=$(jq -r '.name | @uri' <<<"$env")
    policies='[]'
    if jq -e '.deployment_branch_policy.custom_branch_policies' <<<"$env" >/dev/null; then
        policies=$(api "environments/$name/deployment-branch-policies?per_page=100" --paginate --slurp |
            jq '[.[] | .branch_policies[] | {type, name}]')
    fi
    deployment=$(api "deployments?environment=$name&per_page=1" |
        jq '.[0] | if . then {id, sha, task, creator: .creator.login} else null end')
    status=null
    if [[ "$deployment" != null ]]; then
        id=$(jq -r '.id' <<<"$deployment")
        status=$(api "deployments/$id/statuses?per_page=1" |
            jq '.[0] | if . then {state, creator: .creator.login} else null end')
    fi
    jq --argjson policies "$policies" --argjson deployment "$deployment" --argjson status "$status" \
        '. + {policies: $policies, latest_deployment: $deployment, latest_status: $status}' <<<"$env"
done <<<"$environments")

jq -s --argjson rules "$rules" '{main_rules: $rules, environments: .}' <<<"$snapshot"
