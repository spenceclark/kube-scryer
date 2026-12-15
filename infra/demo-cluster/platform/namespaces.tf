# Namespaces first, then everything that lives in them.
resource "kubernetes_manifest" "namespace" {
  for_each = local.cluster_docs["namespaces.yaml"]
  manifest = each.value
}

# Quotas and LimitRanges for shop and batch.
resource "kubernetes_manifest" "quota" {
  for_each   = local.cluster_docs["quotas.yaml"]
  manifest   = each.value
  depends_on = [kubernetes_manifest.namespace]
}
