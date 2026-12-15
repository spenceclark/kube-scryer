# Every YAML document under k8s/<namespace>/<app>/, keyed kind/namespace/name, split into the
# healthy set (here) and the fault set (chaos.tf). Nothing waits: kubernetes_manifest only waits
# when given a wait block, so a broken workload never hangs an apply.

locals {
  k8s_root = "${path.module}/../k8s"

  # Folders (namespace/app) that hold deliberate faults outside the chaos namespace.
  chaos_apps = toset([
    "batch/failing-cron",
    "batch/flaky-job",
    "batch/quota-blocked",
    "shop/pinned-hpa",
    "shop/traffic-burst",
  ])

  # _cluster and _kind are one level deep, so this glob skips them.
  k8s_files = fileset(local.k8s_root, "*/*/*.yaml")

  k8s_raw = merge([
    for f in local.k8s_files : {
      for d in provider::kubernetes::manifest_decode_multi(file("${local.k8s_root}/${f}")) :
      "${d.kind}/${try(d.metadata.namespace, "")}/${d.metadata.name}" => {
        manifest = d
        app      = dirname(f)
        chaos    = startswith(f, "chaos/") || contains(local.chaos_apps, dirname(f))
      }
    }
  ]...)

  # kubernetes_manifest cannot round-trip a Secret's stringData (the API server folds it into
  # data), so the fixtures keep stringData for kubectl and Terraform sends base64 data instead.
  k8s_docs = merge(local.k8s_raw, {
    for k, v in local.k8s_raw : k => merge(v, {
      manifest = merge(
        { for attr, value in v.manifest : attr => value if attr != "stringData" },
        { data = merge(try(v.manifest.data, {}), { for sk, sv in v.manifest.stringData : sk => base64encode(sv) }) },
      )
    }) if v.manifest.kind == "Secret" && can(v.manifest.stringData)
  })

  # Fields the cluster owns after creation. Jobs get controller labels added to their template
  # and selector; a document can add more with the kubescryer.dev/tf-computed-fields annotation
  # (stuck-rollout uses it so a re-apply does not undo its v2 image).
  computed_fields = {
    for k, v in local.k8s_docs : k => concat(
      ["metadata.labels", "metadata.annotations"],
      v.manifest.kind == "Job" ? ["spec.selector", "spec.template.metadata.labels"] : [],
      compact(split(",", try(v.manifest.metadata.annotations["kubescryer.dev/tf-computed-fields"], ""))),
    )
  }

  healthy_docs = { for k, v in local.k8s_docs : k => v if !v.chaos }
  chaos_docs   = { for k, v in local.k8s_docs : k => v if v.chaos && var.enable_chaos }
}

resource "kubernetes_manifest" "healthy" {
  for_each = local.healthy_docs

  manifest        = each.value.manifest
  computed_fields = local.computed_fields[each.key]

  field_manager {
    force_conflicts = true
  }

  depends_on = [helm_release.online_boutique, helm_release.podinfo]
}
