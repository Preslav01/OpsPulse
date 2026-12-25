pipeline {
    agent any
    stages {
        stage('Test') {
            steps {
                sh 'python3 -m unittest discover -s tests -v'
            }
        }
        stage('Build image') {
            steps {
                sh 'docker build -t opspulse:ci .'
            }
        }
        stage('Smoke test') {
            steps {
                sh 'docker run --rm opspulse:ci --version'
            }
        }
    }
}
