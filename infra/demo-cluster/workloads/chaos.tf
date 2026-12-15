# The deliberate faults, switched off as a group with enable_chaos = false. No waiting of any
# kind, so CrashLoopBackOff, Pending and the rest never fail or hang an apply.
resource "kubernetes_manifest" "chaos" {
  for_each = local.chaos_docs

  manifest        = each.value.manifest
  computed_fields = local.computed_fields[each.key]

  field_manager {
    force_conflicts = true
  }

  depends_on = [kubernetes_manifest.healthy]
}
