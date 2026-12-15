# Online Boutique: 11 services, redis-cart and the built-in load generator. Waits for the healthy
# app to come up; its frontend is reached through ingress-nginx, not its own load balancer.
resource "helm_release" "online_boutique" {
  name      = "onlineboutique"
  namespace = "shop"
  chart     = "oci://us-docker.pkg.dev/online-boutique-ci/charts/onlineboutique"
  version   = "0.10.7"
  wait      = true
  timeout   = 900

  values = [yamlencode({
    # The default is a LoadBalancer Service: a second billable DO load balancer.
    frontend = { externalService = false }
    # The frontend-check initContainer sets no requests, which shop's ResourceQuota rejects.
    loadGenerator = { checkFrontendInitContainer = false }
    # The two Python gRPC services spin at their 200m CPU limit on DOKS (73% of periods
    # throttled), so their 1 s gRPC probes time out and they crash-loop. Measured 15 Dec.
    emailService = { resources = {
      requests = { cpu = "100m", memory = "64Mi" }
      limits   = { cpu = "1", memory = "128Mi" }
    } }
    recommendationService = { resources = {
      requests = { cpu = "100m", memory = "220Mi" }
      limits   = { cpu = "1", memory = "450Mi" }
    } }
  })]
}

resource "kubernetes_ingress_v1" "shop" {
  metadata {
    name      = "shop"
    namespace = "shop"
  }
  spec {
    ingress_class_name = "nginx"
    rule {
      host = "shop.${local.ingress_ip}.nip.io"
      http {
        path {
          path      = "/"
          path_type = "Prefix"
          backend {
            service {
              name = "frontend"
              port {
                number = 80
              }
            }
          }
        }
      }
    }
  }
  wait_for_load_balancer = false
  depends_on             = [helm_release.online_boutique]
}

# podinfo: tiny and well behaved. Its HPA (1 to 5 on CPU) swings with traffic-burst.
resource "helm_release" "podinfo" {
  name      = "podinfo"
  namespace = "shop"
  chart     = "oci://ghcr.io/stefanprodan/charts/podinfo"
  version   = "7.0.0"
  wait      = true

  values = [yamlencode({
    replicaCount = 1
    nodeSelector = { pool = "workers" }
    # Idle podinfo uses about 6m; with a 10m request the HPA sat at max even with no load.
    resources = {
      requests = { cpu = "50m", memory = "32Mi" }
      limits   = { cpu = "300m", memory = "128Mi" }
    }
    hpa = { enabled = true, maxReplicas = 5, cpu = 50 }
    ingress = {
      enabled   = true
      className = "nginx"
      hosts = [{
        host  = "podinfo.${local.ingress_ip}.nip.io"
        paths = [{ path = "/", pathType = "ImplementationSpecific" }]
      }]
    }
  })]
}

output "urls" {
  value = {
    shop    = "http://shop.${local.ingress_ip}.nip.io"
    podinfo = "http://podinfo.${local.ingress_ip}.nip.io"
  }
}
