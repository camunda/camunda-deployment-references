package utils

import (
	"context"
	"encoding/base64"
	"fmt"
	"github.com/aws/aws-sdk-go-v2/service/eks/types"
	"github.com/gruntwork-io/terratest/modules/k8s"
	"github.com/stretchr/testify/require"
	corev1 "k8s.io/api/core/v1"
	"k8s.io/apimachinery/pkg/api/errors"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/watch"
	"k8s.io/client-go/informers"
	"k8s.io/client-go/kubernetes"
	"k8s.io/client-go/rest"
	"k8s.io/client-go/tools/cache"
	"os/exec"
	"sigs.k8s.io/aws-iam-authenticator/pkg/token"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	batchv1 "k8s.io/api/batch/v1"
)

// WaitForJobCompletion waits for the Job jobName to finish. It returns nil once the Job is
// Complete, an error with the Job's failure reason as soon as it is Failed, and a timeout
// error once timeout has elapsed in total.
func WaitForJobCompletion(clientset kubernetes.Interface, namespace, jobName string, timeout time.Duration, listOptions metav1.ListOptions) error {
	ctx, cancel := context.WithTimeout(context.Background(), timeout)
	defer cancel()

	// Watch for job events
	watcher, err := clientset.BatchV1().Jobs(namespace).Watch(ctx, listOptions)
	if err != nil {
		return fmt.Errorf("error creating watcher: %v", err)
	}
	defer watcher.Stop()

	// Channel to receive events
	eventChan := watcher.ResultChan()

	// Loop to wait for job completion
	for {
		select {
		case event, ok := <-eventChan:
			if !ok {
				if ctx.Err() != nil {
					return fmt.Errorf("timeout: job %s did not complete after %v", jobName, timeout)
				}
				return fmt.Errorf("watch on job %s closed before the job finished", jobName)
			}
			if event.Type == watch.Error {
				return fmt.Errorf("watch on job %s failed: %v", jobName, errors.FromObject(event.Object))
			}
			job, ok := event.Object.(*batchv1.Job)
			if !ok {
				return fmt.Errorf("unexpected event received: %v", event)
			}
			if job.Name != jobName {
				continue
			}
			// CompletionTime is only set on success, so a failed Job is detected by its condition
			for _, condition := range job.Status.Conditions {
				if condition.Status != corev1.ConditionTrue {
					continue
				}
				switch condition.Type {
				case batchv1.JobComplete:
					return nil
				case batchv1.JobFailed:
					return fmt.Errorf("job %s failed: %s: %s", jobName, condition.Reason, condition.Message)
				}
			}
		case <-ctx.Done():
			return fmt.Errorf("timeout: job %s did not complete after %v", jobName, timeout)
		}
	}
}

// DescribeJob returns the conditions of the Job jobName and the status, events and logs of
// its pods, so that a failed Job can be explained once the cluster is destroyed.
func DescribeJob(clientset kubernetes.Interface, namespace, jobName string) string {
	ctx := context.Background()
	var b strings.Builder

	job, err := clientset.BatchV1().Jobs(namespace).Get(ctx, jobName, metav1.GetOptions{})
	if err != nil {
		fmt.Fprintf(&b, "job %s/%s: %v\n", namespace, jobName, err)
	} else {
		fmt.Fprintf(&b, "job %s/%s: active=%d succeeded=%d failed=%d\n", namespace, jobName, job.Status.Active, job.Status.Succeeded, job.Status.Failed)
		for _, condition := range job.Status.Conditions {
			fmt.Fprintf(&b, "  condition %s=%s reason=%s message=%s\n", condition.Type, condition.Status, condition.Reason, condition.Message)
		}
	}

	pods, err := clientset.CoreV1().Pods(namespace).List(ctx, metav1.ListOptions{LabelSelector: batchv1.JobNameLabel + "=" + jobName})
	if err != nil {
		fmt.Fprintf(&b, "pods of job %s: %v\n", jobName, err)
		return b.String()
	}
	for _, pod := range pods.Items {
		fmt.Fprintf(&b, "pod %s: phase=%s reason=%s message=%s\n", pod.Name, pod.Status.Phase, pod.Status.Reason, pod.Status.Message)
		for _, status := range pod.Status.ContainerStatuses {
			if terminated := status.State.Terminated; terminated != nil {
				fmt.Fprintf(&b, "  container %s terminated: exitCode=%d reason=%s\n", status.Name, terminated.ExitCode, terminated.Reason)
			} else if waiting := status.State.Waiting; waiting != nil {
				fmt.Fprintf(&b, "  container %s waiting: reason=%s message=%s\n", status.Name, waiting.Reason, waiting.Message)
			}
		}

		events, err := clientset.CoreV1().Events(namespace).List(ctx, metav1.ListOptions{FieldSelector: "involvedObject.name=" + pod.Name})
		if err != nil {
			fmt.Fprintf(&b, "  events: %v\n", err)
		} else {
			for _, event := range events.Items {
				fmt.Fprintf(&b, "  event %s %s: %s\n", event.Type, event.Reason, event.Message)
			}
		}

		logs, err := clientset.CoreV1().Pods(namespace).GetLogs(pod.Name, &corev1.PodLogOptions{}).DoRaw(ctx)
		if err != nil {
			fmt.Fprintf(&b, "  logs: %v\n", err)
		} else {
			fmt.Fprintf(&b, "  logs:\n%s\n", logs)
		}
	}
	return b.String()
}

func CreateIfNotExistsNamespace(t *testing.T, kubeCtlOptions *k8s.KubectlOptions, namespace string) {
	_, errFindNamespace := k8s.GetNamespaceE(t, kubeCtlOptions, namespace)
	if errFindNamespace != nil {
		if errors.IsNotFound(errFindNamespace) {
			k8s.CreateNamespace(t, kubeCtlOptions, namespace)
		} else {
			require.NoError(t, errFindNamespace)
		}
	}
}

func CreateIfNotExistsServiceAccount(t *testing.T, kubeCtlOptions *k8s.KubectlOptions, serviceAccountName string, annotations map[string]string) {
	_, errFindSA := k8s.GetServiceAccountE(t, kubeCtlOptions, serviceAccountName)
	if errFindSA != nil {
		if errors.IsNotFound(errFindSA) {
			// Create service account with annotations if it does not exist
			serviceAccount := &corev1.ServiceAccount{
				ObjectMeta: metav1.ObjectMeta{
					Name:        serviceAccountName,
					Namespace:   kubeCtlOptions.Namespace,
					Annotations: annotations,
				},
			}
			clientset, errClient := k8s.GetKubernetesClientFromOptionsE(t, kubeCtlOptions)
			require.NoError(t, errClient)
			_, errSA := clientset.CoreV1().ServiceAccounts(kubeCtlOptions.Namespace).Create(context.Background(), serviceAccount, metav1.CreateOptions{})
			require.NoError(t, errSA)
		} else {
			require.NoError(t, errFindSA)
		}
	}
}

func GenerateKubeConfigFromAWS(t *testing.T, region, clusterName, awsProfile, configOutputPath string) {
	cmd := exec.Command("aws", "eks", "--region", region, "update-kubeconfig", "--name", clusterName, "--profile", awsProfile, "--kubeconfig", configOutputPath)
	_, errCmdKubeProfile := cmd.Output()
	require.NoError(t, errCmdKubeProfile)
}

// WaitUntilKubeClusterIsReady waits until the kube cluster is read or returns an error
func WaitUntilKubeClusterIsReady(cluster *types.Cluster, timeout time.Duration, expectedNodesCount uint64) error {
	// https://github.com/kubernetes/client-go
	// https://www.rushtehrani.com/post/using-kubernetes-api
	// https://rancher.com/using-kubernetes-api-go-kubecon-2017-session-recap
	// https://gianarb.it/blog/kubernetes-shared-informer
	// https://stackoverflow.com/questions/60547409/unable-to-obtain-kubeconfig-of-an-aws-eks-cluster-in-go-code/60573982#60573982

	fmt.Printf("Expecting %d nodes to join cluster %s\n", expectedNodesCount, *cluster.Name)

	clientSet, err := NewKubeClientSet(cluster)
	if err != nil {
		return err
	}

	factory := informers.NewSharedInformerFactory(clientSet, 0)
	informer := factory.Core().V1().Nodes().Informer()
	stopChannel := make(chan struct{})
	var countOfWorkerNodes uint64 = 0

	_, errEventHandler := informer.AddEventHandler(cache.ResourceEventHandlerFuncs{
		AddFunc: func(obj interface{}) {
			node := obj.(*corev1.Node)
			fmt.Printf("Worker Node %s has joined the EKS cluster at %s\n", node.Name, node.CreationTimestamp)
			atomic.AddUint64(&countOfWorkerNodes, 1)

			// this will not prevent race condition, a lock on the
			// operation would be necessary, in case of too many nodes
			// joining the cluster, this function will panic
			if countOfWorkerNodes == expectedNodesCount {
				stopChannel <- struct{}{}
			} else if countOfWorkerNodes > expectedNodesCount {
				fmt.Printf("Warning: More nodes (%d) than expected (%d) have joined the cluster.\n", countOfWorkerNodes, expectedNodesCount)
			}
		},
	})
	if errEventHandler != nil {
		return errEventHandler
	}

	go informer.Run(stopChannel)
	go func() {
		// wait to receive a signal to close the channel
		<-stopChannel
		close(stopChannel)
	}()

	select {
	case <-stopChannel:
		msg := "All worker nodes have joined the Kube cluster"
		fmt.Println(msg)
	case <-time.After(timeout):
		msg := "Not all worker nodes have joined the Kube cluster"
		fmt.Println(msg)
		return errors.NewResourceExpired(msg)
	}
	return nil
}

// NewKubeClientSet generate a kubernetes.Clientset from an EKS Cluster
func NewKubeClientSet(cluster *types.Cluster) (*kubernetes.Clientset, error) {
	ctx := context.Background()
	gen, err := token.NewGenerator(true, false)
	if err != nil {
		return nil, err
	}
	opts := &token.GetTokenOptions{
		ClusterID: *cluster.Name,
	}
	tok, err := gen.GetWithOptions(ctx, opts)
	if err != nil {
		return nil, err
	}
	ca, err := base64.StdEncoding.DecodeString(*cluster.CertificateAuthority.Data)
	if err != nil {
		return nil, err
	}
	clientSet, err := kubernetes.NewForConfig(
		&rest.Config{
			Host:        *cluster.Endpoint,
			BearerToken: tok.Token,
			TLSClientConfig: rest.TLSClientConfig{
				CAData: ca,
			},
		},
	)
	if err != nil {
		return nil, err
	}
	return clientSet, nil
}
