package mviinet

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"sort"
	"strings"
)

const (
	DefaultDiscoveryPort = 39070
	DefaultHTTPPort      = 39071
	DefaultTelemetryPort = 39072
	DefaultServicePort   = 17775
	DiscoveryMagic       = "MVII_NETLOADER_DISCOVER_V1"
	ResponseMagic        = "MVII_SENDER_HERE_V1"
	ServiceMagic         = "MVII_SERVICE_V1"
	ServiceCommandMagic  = "MVII_SERVICE_COMMAND_V1"
	ServiceAckMagic      = "MVII_SERVICE_ACK_V1"
	FileBeginMagic       = "MVII_FILE_BEGIN_V1"
	FileChunkMagic       = "MVII_FILE_CHUNK_V1"
	FileEndMagic         = "MVII_FILE_END_V1"
	FileAckMagic         = "MVII_FILE_ACK_V1"
	HostExecReqMagic     = "MVII_HOST_EXEC_REQ_V1"
	HostExecOutMagic     = "MVII_HOST_EXEC_OUT_V1"
	HostExecDoneMagic    = "MVII_HOST_EXEC_DONE_V1"
)

type File struct {
	Path   string `json:"path"`
	Size   int64  `json:"size"`
	SHA256 string `json:"sha256"`
}

type Manifest struct {
	Name  string `json:"name"`
	Root  string `json:"root"`
	Files []File `json:"files"`
}

func BuildManifest(root string) (Manifest, error) {
	root, err := filepath.Abs(root)
	if err != nil {
		return Manifest{}, err
	}
	info, err := os.Stat(root)
	if err != nil {
		return Manifest{}, err
	}
	if !info.IsDir() {
		return Manifest{}, fmt.Errorf("%s is not a directory", root)
	}

	var files []File
	err = filepath.WalkDir(root, func(path string, entry os.DirEntry, walkErr error) error {
		if walkErr != nil {
			return walkErr
		}
		if entry.IsDir() {
			return nil
		}
		if strings.HasPrefix(entry.Name(), ".") {
			return nil
		}
		rel, err := filepath.Rel(root, path)
		if err != nil {
			return err
		}
		rel = filepath.ToSlash(rel)
		sum, size, err := HashFile(path)
		if err != nil {
			return err
		}
		files = append(files, File{Path: rel, Size: size, SHA256: sum})
		return nil
	})
	if err != nil {
		return Manifest{}, err
	}
	sort.Slice(files, func(i, j int) bool { return files[i].Path < files[j].Path })
	return Manifest{Name: "Minos VII", Root: root, Files: files}, nil
}

func HashFile(path string) (string, int64, error) {
	file, err := os.Open(path)
	if err != nil {
		return "", 0, err
	}
	defer file.Close()
	hash := sha256.New()
	size, err := io.Copy(hash, file)
	if err != nil {
		return "", size, err
	}
	return hex.EncodeToString(hash.Sum(nil)), size, nil
}

func EncodeManifest(m Manifest) ([]byte, error) {
	return json.MarshalIndent(m, "", "  ")
}

func CleanRelativePath(path string) (string, error) {
	path = strings.ReplaceAll(path, "\\", "/")
	path = strings.TrimPrefix(path, "/")
	clean := filepath.Clean(filepath.FromSlash(path))
	if clean == "." || clean == "" || clean == ".." || strings.HasPrefix(clean, ".."+string(filepath.Separator)) {
		return "", fmt.Errorf("invalid relative path %q", path)
	}
	return clean, nil
}
